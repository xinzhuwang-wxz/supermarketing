"""Owned Pillow process for a single fixed cover operation (no shell or arbitrary commands)."""
import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID


def publish(path, value):
    temporary=path.with_suffix(".pending")
    temporary.write_bytes(value)
    temporary.replace(path)


def render(folder, hold):
    from io import BytesIO
    from hashlib import sha256
    from PIL import Image
    if hold:
        while not (folder/"release-cover").is_file():
            time.sleep(.1)
    spec=json.loads((folder/"recipe.json").read_text())
    from easel import sku_library
    from easel.shared_objects import load_blob
    from easel.style_references import allowed_asset, cover_image
    with sku_library.connect(folder.parent.parent) as db:
        current=sku_library.allow(db,spec["assetId"],"production",account=spec["accountId"])
        if current["version"]!=spec["assetVersion"] or current["digest"]!=spec["sourceSha256"]:
            raise ValueError("素材版本或许可已变化")
        original=load_blob(db, "blob", current["digest"])
        reference_bytes = None
        style = spec.get("coverStyle")
        if style:
            reference = allowed_asset(db, spec["accountId"], style)
            reference_bytes = load_blob(db, "blob", reference["digest"])
    size=spec["size"]
    if type(size) is not int or not 32<=size<=2048:
        raise ValueError("无效的首图输出规格")
    image_bytes=BytesIO()
    with Image.open(BytesIO(original)) as source:
        source.load()
        from PIL import ImageOps
        if spec.get("frame") == "near":
            side = max(1, min(source.size) * 2 // 3)
            source = ImageOps.fit(source, (side, side), bleed=1/6)
        elif spec.get("frame") == "wide":
            source = ImageOps.pad(source.convert("RGB"), (size, size), color="white")
            source = ImageOps.expand(source, border=max(1, size // 12), fill="white")
        cover_image(source, size, reference_bytes).save(image_bytes, format="PNG")
    data=image_bytes.getvalue()
    with Image.open(BytesIO(data)) as checked:
        if checked.size!=(size,size):
            raise ValueError("首图尺寸不符")
        checked.verify()
    publish(folder/"cover.png",data)
    publish(folder/"completion.json",json.dumps({"requestId":spec["requestId"],"size":len(data),
            "sha256":sha256(data).hexdigest(),"width":size,"height":size}).encode())


def main():
    stage, folder, request_id, flag, lease_fd=sys.argv[1:]
    folder=Path(folder).resolve()
    UUID(folder.name)
    UUID(request_id)
    if flag not in ("render-now","hold-fixture"):
        return 2
    if stage=="supervise":
        # EOF before ownership is persisted means no child and no work.
        if sys.stdin.buffer.readline()!=b"begin\n":
            return 1
        # The renderer owns the same lease even if this supervisor exits.
        return subprocess.run([sys.executable,__file__,"render",str(folder),request_id,flag,lease_fd],
                              stdin=subprocess.DEVNULL,pass_fds=(int(lease_fd),),check=False).returncode
    if stage!="render":
        return 2
    try:
        spec=json.loads((folder/"recipe.json").read_text())
        if spec["requestId"]!=request_id:
            return 2
        render(folder,flag=="hold-fixture")
    except Exception:
        publish(folder/"failure.json",json.dumps({"requestId":request_id,"error":"本地首图解码或渲染失败"}).encode())
        return 1
    return 0


if __name__=="__main__":
    sys.exit(main())
