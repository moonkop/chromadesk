"""Local image preparation, ArgyllCMS measurement, and profile export."""

import base64
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import exifread
import numpy as np
from PIL import Image, ImageOps
import rawpy
import tifffile


ENGINE = Path(__file__).resolve().parent
RENDERED = {".tif", ".tiff", ".jpg", ".jpeg", ".png"}
RAW = {".dng", ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".raf", ".orf",
       ".rw2", ".pef", ".srw", ".raw", ".rwl", ".3fr", ".iiq"}
ILLUMINANTS = {"D50", "D55", "D65", "D75", "StdA", "ISOStudioTungsten"}
SAMPLE_SIZE = 32
CELL_SIZE = 48
MARGIN = 16
PREVIEW_SIZE = (1700, 1500)
# ProPhoto RGB to XYZ D50, then XYZ D50 to linear sRGB.
PROPHOTO_TO_SRGB = np.array([
    [3.1338561, -1.6168667, -0.4906146],
    [-0.9787684, 1.9161415, 0.0334540],
    [0.0719453, -0.2289914, 1.4052427],
], dtype=np.float32) @ np.array([
    [0.7976749, 0.1351917, 0.0313534],
    [0.2880402, 0.7118741, 0.0000857],
    [0.0, 0.0, 0.8252100],
], dtype=np.float32)


def metadata(path):
    model = make = ""
    try:
        with path.open("rb") as file:
            tags = exifread.process_file(file, details=False)
        unique = tags.get("Image UniqueCameraModel") or tags.get("Image Unique Camera Model")
        if unique:
            return str(unique).strip()
        model, make = (str(tags.get(key, "")).strip() for key in ("Image Model", "Image Make"))
    except (ValueError, TypeError, OSError, IndexError, KeyError):
        pass
    if not model or path.suffix.lower() == ".dng":
        try:
            with Image.open(path) as photo:
                tags = photo.getexif()
                if tags.get(50708):
                    return str(tags[50708]).strip()
                model = str(tags.get(272, model)).strip()
                make = str(tags.get(271, make)).strip()
        except (ValueError, TypeError, OSError):
            pass
    if not model or not make or model.casefold().startswith(make.casefold()):
        return model
    # These manufacturers typically store their Adobe model with the make prepended.
    if make.casefold() == "canon":
        return f"Canon {model}"
    return model


def orient_tiff(array, orientation):
    transforms = {
        2: lambda a: a[:, ::-1], 3: lambda a: a[::-1, ::-1],
        4: lambda a: a[::-1], 5: lambda a: a.transpose(1, 0, 2),
        6: lambda a: np.rot90(a, -1), 7: lambda a: a.transpose(1, 0, 2)[::-1, ::-1],
        8: lambda a: np.rot90(a),
    }
    return transforms.get(orientation, lambda a: a)(array)


def read_pixels(path, preview=False, camera_space=False):
    suffix = path.suffix.lower()
    if not path.is_file():
        raise ValueError("找不到照片。")
    if suffix in RAW:
        with path.open("rb") as source, rawpy.imread(source) as raw:
            if raw.num_colors != 3 or not raw.color_desc.startswith(b"RGB"):
                raise ValueError("此 RAW 的传感器通道布局无法生成三通道相机配置。")
            processing = {"use_camera_wb": True} if preview else {"user_wb": (1, 1, 1, 1)}
            return raw.postprocess(
                output_color=rawpy.ColorSpace.sRGB if preview and not camera_space else rawpy.ColorSpace.raw,
                gamma=(1, 1), output_bps=16, no_auto_bright=True,
                no_auto_scale=False, use_auto_wb=False, half_size=False, **processing,
            ), "raw"
    if suffix in {".tif", ".tiff"}:
        with tifffile.TiffFile(path) as file:
            page = file.pages[0]
            orientation = page.tags["Orientation"].value if "Orientation" in page.tags else 1
            if page.photometric is None or page.photometric.name != "RGB":
                raise ValueError("请使用 RGB TIFF。")
            array = page.asarray()
            if page.axes == "SYX":
                array = np.moveaxis(array, 0, -1)
            if (array.ndim != 3 or array.shape[-1] not in (3, 4)
                    or array.dtype.kind != "u" or array.dtype.itemsize not in (1, 2)):
                raise ValueError("请使用 8 位或 16 位 RGB TIFF。")
            return orient_tiff(array[:, :, :3], orientation), "rendered"
    if suffix not in RENDERED:
        raise ValueError("请打开 DNG、相机 RAW、RGB TIFF、JPEG 或 PNG。")
    with Image.open(path) as photo:
        if photo.mode not in {"RGB", "RGBA", "P"}:
            raise ValueError("请使用 RGB 照片。")
        if suffix == ".png":
            with path.open("rb") as file:
                header = file.read(26)
            if len(header) > 24 and header[24] == 16:
                raise ValueError("请将 16 位 PNG 转存为 16 位 RGB TIFF。")
        photo = ImageOps.exif_transpose(photo).convert("RGB")
        if preview:
            photo.thumbnail(PREVIEW_SIZE, Image.Resampling.LANCZOS)
        return np.asarray(photo), "rendered"


def preview_pixels(pixels):
    height, width = pixels.shape[:2]
    max_width, max_height = PREVIEW_SIZE
    step = max(1, min(width // max_width, height // max_height))
    return pixels[::step, ::step]


def srgb_bytes(linear):
    linear = np.clip(linear, 0, 1)
    encoded = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - 0.055)
    return np.rint(encoded * 255).astype(np.uint8)


def preview_jpeg(pixels):
    image = Image.fromarray(pixels)
    image.thumbnail(PREVIEW_SIZE, Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=91)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def preview(path):
    pixels, kind = read_pixels(path, preview=True)
    small = preview_pixels(pixels)
    scale = None
    if kind == "raw":
        scaled = small.astype(np.float32)
        scale = max(float(np.percentile(scaled, 99.7)), 1500.0)
        small = srgb_bytes(scaled / scale)
    elif small.dtype.itemsize == 2:
        small = (small >> 8).astype(np.uint8)
    return {
        "image": preview_jpeg(small),
        "kind": kind,
        "model": metadata(path),
        "displayScale": scale,
    }


def references():
    data = json.loads((ENGINE / "spyder-photo.json").read_text(encoding="utf-8"))
    return {patch["id"]: patch["lab"] for patch in data}


def lab_to_xyz(lab):
    lightness, a, b = lab
    y = (lightness + 16) / 116
    x, z = y + a / 500, y - b / 200
    delta = 6 / 29
    return [white * (value ** 3 if value > delta else 3 * delta**2 * (value - 4 / 29))
            for value, white in zip((x, y, z), (96.422, 100, 82.521))]


def homography(corners, width, height):
    points = np.asarray(corners, dtype=float)
    if points.shape != (4, 2) or not np.isfinite(points).all() or not ((0 <= points) & (points <= 1)).all():
        raise ValueError("每页需要标记四个有效色块中心。")
    points *= [width - 1, height - 1]
    edges = np.roll(points, -1, axis=0) - points
    if np.min(np.linalg.norm(edges, axis=1)) < 36:
        raise ValueError("色卡在画面中的尺寸太小，无法可靠采样。")
    next_edges = np.roll(edges, -1, axis=0)
    turns = edges[:, 0] * next_edges[:, 1] - edges[:, 1] * next_edges[:, 0]
    if np.any(turns <= 0):
        raise ValueError("请按左上、右上、右下、左下顺序标记每页。")
    matrix, target = [], []
    for (x, y), (u, v) in zip(((0, 0), (3, 0), (3, 5), (0, 5)), points):
        matrix.extend(([x, y, 1, 0, 0, 0, -u*x, -u*y], [0, 0, 0, x, y, 1, -v*x, -v*y]))
        target.extend((u, v))
    return np.append(np.linalg.solve(matrix, target), 1).reshape((3, 3))


def sampled_chart(pixels, corners, raw):
    height, width = pixels.shape[:2]
    if len(corners) != 2:
        raise ValueError("请完成色卡左右两页的标记。")
    chart = np.zeros((2*MARGIN + 6*CELL_SIZE, 2*MARGIN + 8*CELL_SIZE, 3), dtype=np.uint16)
    offset = np.linspace(-0.26, 0.26, SAMPLE_SIZE)
    xx, yy = np.meshgrid(offset, offset)
    ones = np.ones(xx.size)
    clipped = []
    means = {}
    for panel_index, panel in enumerate(corners):
        transform = homography(panel, width, height)
        for column in range(4):
            for row in range(6):
                samples = transform @ np.array([xx.ravel() + column, yy.ravel() + row, ones])
                if np.any(samples[2] <= 1e-9):
                    raise ValueError("标记导致采样区域无法投影，请重新对齐。")
                x, y = np.rint(samples[:2] / samples[2]).astype(int)
                if np.any((x < 0) | (x >= width) | (y < 0) | (y >= height)):
                    raise ValueError("部分采样区域超出照片，请检查四角标记。")
                rgb = pixels[y, x]
                if rgb.dtype.itemsize == 1:
                    rgb = rgb.astype(np.uint16) * 257
                col = panel_index * 4 + column
                name = chr(ord("A") + col) + str(row + 1)
                if np.any(np.mean(rgb >= 65470, axis=0) > 0.05):
                    clipped.append(name)
                means[name] = np.mean(rgb) / 65535
                top, left = MARGIN + row*CELL_SIZE, MARGIN + col*CELL_SIZE
                chart[top:top+SAMPLE_SIZE, left:left+SAMPLE_SIZE] = rgb.reshape((SAMPLE_SIZE, SAMPLE_SIZE, 3))
    for col in ("D", "E"):
        gray = [means[f"{col}{row}"] for row in range(1, 7)]
        if gray[0] < gray[-1] * 1.45 or sum(a > b for a, b in zip(gray, gray[1:])) < 4:
            raise ValueError(f"{col} 列灰阶方向或亮度异常。请检查两页的位置、标记和光照。")
    if raw and len(clipped) > 5:
        raise ValueError(f"有 {len(clipped)} 个色块出现高光剪切，请降低曝光后重新拍摄。")
    return chart, clipped


def write_argyll_inputs(directory):
    refs = {key: lab_to_xyz(lab) for key, lab in references().items()}
    rows = [f"{key} " + " ".join(f"{value:.8f}" for value in color) for key, color in refs.items()]
    cie = (
        'IT8.7/2\nORIGINATOR "darktable / Daniel Hauck"\n'
        'DESCRIPTOR "Datacolor Spyder Checkr Photo (D50)"\n'
        'NUMBER_OF_FIELDS 4\nBEGIN_DATA_FORMAT\nSAMPLE_ID XYZ_X XYZ_Y XYZ_Z\n'
        'END_DATA_FORMAT\nNUMBER_OF_SETS 48\nBEGIN_DATA\n' + "\n".join(rows) + "\nEND_DATA\n"
    )
    (directory / "photo.cie").write_text(cie, encoding="ascii")
    x, y = 2*MARGIN + 8*CELL_SIZE - 1, 2*MARGIN + 6*CELL_SIZE - 1
    ticks_x = [MARGIN + k*CELL_SIZE + j for k in range(8) for j in (0, SAMPLE_SIZE)]
    ticks_y = [MARGIN + k*CELL_SIZE + j for k in range(6) for j in (0, SAMPLE_SIZE)]
    shrink = 3
    lines = [
        "BOXES 48", f"F _ _ 0 0 {x} 0 {x} {y} 0 {y}",
        f"X A H 1 6 {SAMPLE_SIZE} {SAMPLE_SIZE} {MARGIN} {MARGIN} {CELL_SIZE} {CELL_SIZE}",
        "", f"BOX_SHRINK {shrink}", "", "REF_ROTATION 0.0", "",
        f"XLIST {len(ticks_x)}", *[f"{n} 1.0 1.0" for n in ticks_x], "",
        f"YLIST {len(ticks_y)}", *[f"{n} 1.0 1.0" for n in ticks_y], "",
        "EXPECTED XYZ 48", *rows, "",
    ]
    (directory / "photo.cht").write_text("\n".join(lines), encoding="ascii")
    return f"0,0,{x},0,{x},{y},0,{y}"


def run_tool(executable, args, directory):
    try:
        result = subprocess.run(
            [str(executable), *args], cwd=directory, capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"{executable.name} 无法完成处理：{error}") from error
    log = (result.stdout + result.stderr).decode("utf-8", errors="replace").strip()
    if result.returncode:
        raise ValueError(f"{executable.name} 处理失败（{result.returncode}）。\n{log[-1800:]}")
    return log


def preview_profile(request):
    photo = Path(request["photo"])
    profile = Path(request["profile"])
    dcamprof = Path(request["dcamprof"]).resolve()
    if photo.suffix.lower() not in RAW or profile.suffix.lower() != ".dcp" or not profile.is_file():
        raise ValueError("预览需要原始 RAW 照片和已生成的 DCP 文件。")
    if not dcamprof.is_file():
        raise ValueError("请在工具设置中定位 DCamProf。")
    scale = float(request["displayScale"])
    if not 1500 <= scale <= 65535:
        raise ValueError("原始预览的曝光比例无效。请重新导入照片。")
    pixels, _ = read_pixels(photo, preview=True, camera_space=True)
    # DCamProf expects white-balanced camera RGB encoded with gamma 1.8 in a TIFF.
    linear = preview_pixels(pixels).astype(np.float32) / 65535
    del pixels
    encoded = np.rint(linear ** (1 / 1.8) * 65535).astype(np.uint16)
    del linear
    with tempfile.TemporaryDirectory(prefix="chromadesk-preview-") as temp:
        directory = Path(temp)
        shutil.copyfile(profile, directory / "current.dcp")
        tifffile.imwrite(directory / "camera.tif", encoded, photometric="rgb", metadata=None)
        run_tool(dcamprof, ["test-profile", "camera.tif", "current.dcp", "calibrated.tif"], directory)
        calibrated = tifffile.imread(directory / "calibrated.tif")
    if calibrated.shape != encoded.shape or calibrated.dtype != np.uint16:
        raise ValueError("DCamProf 返回的预览图尺寸或位深不正确。")
    linear_prophoto = (calibrated.astype(np.float32) / 65535) ** 1.8
    display_rgb = (linear_prophoto @ PROPHOTO_TO_SRGB.T) * (65535 / scale)
    return {"image": preview_jpeg(srgb_bytes(display_rgb))}


def check_measurements(path):
    text = path.read_text(encoding="ascii")
    counts = re.findall(r'^\s*"?([A-H])0?([1-6])"?\s', text, flags=re.M)
    if len(counts) != 48 or len(set(counts)) != 48:
        raise ValueError(f"ArgyllCMS 返回了 {len(set(counts))} 个唯一色块，预期为 48 个。")


def dcp_labels(executable, directory, model, name):
    run_tool(executable, ["dcp2json", "profile.dcp", "export.json"], directory)
    file = directory / "export.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    if not data.get("ColorMatrix1") or not data.get("CalibrationIlluminant1"):
        raise ValueError("生成的 DCP 缺少相机矩阵或光源标签。")
    if not model.isascii() or not name.isascii():
        data["UniqueCameraModel"] = model
        data["ProfileName"] = name
        file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        run_tool(executable, ["json2dcp", "export.json", "profile.dcp"], directory)
        run_tool(executable, ["dcp2json", "profile.dcp", "verify.json"], directory)
        data = json.loads((directory / "verify.json").read_text(encoding="utf-8"))
    if data.get("UniqueCameraModel") != model or data.get("ProfileName") != name:
        raise ValueError("无法保存 DCP 的相机型号或配置名称。")


def publish(source, destination):
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as handle:
            staged = Path(handle.name)
            with source.open("rb") as file:
                shutil.copyfileobj(file, handle)
        os.replace(staged, destination)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def generate(request):
    path = Path(request["photo"])
    destination = Path(request["output"])
    fmt, illuminant = request["format"], request["illuminant"]
    name, model = request["name"].strip(), request["model"].strip()
    if fmt not in {"dcp", "icc"} or destination.suffix.lower() != "." + fmt:
        raise ValueError("导出文件扩展名与所选格式不匹配。")
    if path.resolve() == destination.resolve():
        raise ValueError("请选择其他输出文件。")
    if illuminant not in ILLUMINANTS or not name or len(name) > 100:
        raise ValueError("请填写配置名称并选择有效的光源。")
    if fmt == "dcp" and (not model or len(model) > 100 or any(ord(c) < 32 for c in model)):
        raise ValueError("请输入有效的 Adobe 相机型号（DNG UniqueCameraModel）。")
    scanin = Path(request["scanin"]).resolve()
    dcamprof = Path(request["dcamprof"]).resolve()
    if not scanin.is_file() or not dcamprof.is_file():
        raise ValueError("请在工具设置中定位 ArgyllCMS 和 DCamProf。")
    pixels, kind = read_pixels(path)
    raw = kind == "raw"
    if fmt == "dcp" and not raw:
        raise ValueError("请使用 RAW 或 DNG 照片生成 DCP。")
    chart, clipped = sampled_chart(pixels, request["corners"], raw)
    del pixels
    with tempfile.TemporaryDirectory(prefix="chromadesk-") as temp:
        directory = Path(temp)
        fiducials = write_argyll_inputs(directory)
        tifffile.imwrite(directory / "chart.tif", chart, photometric="rgb", metadata=None)
        run_tool(scanin, ["-F", fiducials, "-G", "1" if raw else "2.2",
                          "chart.tif", "photo.cht", "photo.cie"], directory)
        target = directory / "chart.ti3"
        check_measurements(target)
        result = directory / f"profile.{fmt}"
        if raw:
            flags = ["-i", illuminant, "-I", "D50"]
            if clipped:
                excluded = [name[0] + "0" + name[1] for name in clipped]
                (directory / "excluded.txt").write_text("\n".join(excluded) + "\n", encoding="ascii")
                flags += ["-x", "excluded.txt"]
            run_tool(dcamprof, ["make-profile", *flags, "chart.ti3", "fit.json"], directory)
            if fmt == "dcp":
                run_tool(dcamprof, ["make-dcp", "-n", model if model.isascii() else "Camera",
                                    "-d", name if name.isascii() else "ChromaDesk", "fit.json", result.name], directory)
                dcp_labels(dcamprof, directory, model, name)
            else:
                run_tool(dcamprof, ["make-icc", "-n", name if name.isascii() else "ChromaDesk",
                                    "fit.json", result.name], directory)
        else:
            colprof = scanin.with_name("colprof.exe")
            if not colprof.is_file():
                raise ValueError("普通图像导出需要同一 ArgyllCMS bin 目录中的 colprof.exe。")
            run_tool(colprof, ["-qm", "-as", "-D", name if name.isascii() else "ChromaDesk", "chart"], directory)
            result = directory / "chart.icm"
        if fmt == "icc":
            with result.open("rb") as file:
                header = file.read(128)
            if len(header) != 128 or header[12:20] != b"scnrRGB " or header[36:40] != b"acsp":
                raise ValueError("生成文件缺少有效的 ICC RGB 输入配置头。")
        publish(result, destination)
    return {"output": str(destination), "patches": 48 - (len(clipped) if raw else 0), "clipped": clipped}


def main():
    try:
        action = sys.argv[1]
        request = json.load(sys.stdin)
        if action == "preview":
            result = preview(Path(request["photo"]))
        elif action == "generate":
            result = generate(request)
        elif action == "preview-profile":
            result = preview_profile(request)
        else:
            raise ValueError("未知操作。")
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
