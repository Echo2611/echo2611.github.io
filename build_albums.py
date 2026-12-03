#!/usr/bin/env python3
"""
Build the gallery from your original photos.

  originals/<album-folder>/*.jpg   <- put your full-size photos here (not uploaded)
  originals/<album-folder>/album.txt   (optional) title / place / date / cover / note
  originals/<album-folder>/captions.txt (optional) "IMG_0012.jpg: caption text"
  originals/<album-folder>/videos.txt   (optional) "C0005.MP4: https://vimeo.com/123456789"
                                        (Vimeo or YouTube links; captions.txt works for videos too)

Run:   python3 build_albums.py
It makes web-sized copies in photos/<album-folder>/ and rewrites albums.js.
Needs Pillow:  pip install pillow      (HEIC from iPhone: pip install pillow-heif)
"""
import json, re, urllib.request, urllib.parse
from pathlib import Path
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

ROOT = Path(__file__).parent
SRC, OUT = ROOT / "originals", ROOT / "photos"
MAX_SIDE = 3000      # longest edge in pixels for the web copy
QUALITY = 90         # JPEG quality (changing either rebuilds all photos)
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mts"}
CACHE_FILE = SRC / ".video-cache.json"


def read_videos(path):
    """lines like 'C0005.MP4: https://vimeo.com/123' -> [(key, url)] in file order"""
    out = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*(.*?)\s*:\s*(https?://\S+)\s*$", line)
            if m and not line.strip().startswith("#"):
                out.append((m.group(1), m.group(2)))
    return out


def parse_video(url):
    """return (provider, embed_url) or None"""
    m = re.search(r"vimeo\.com/(?:video/)?(\d+)(?:/([0-9a-f]+))?", url)
    if m:
        vid, h = m.group(1), m.group(2)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        h = h or (q.get("h") or [None])[0]
        embed = f"https://player.vimeo.com/video/{vid}?autoplay=1&dnt=1&title=0&byline=0&portrait=0"
        if h:
            embed += f"&h={h}"
        return "vimeo", embed
    m = re.search(r"(?:youtu\.be/|v=|/embed/|/shorts/)([\w-]{11})", url)
    if m:
        return "youtube", f"https://www.youtube-nocookie.com/embed/{m.group(1)}?autoplay=1&rel=0"
    return None


def video_thumb(url, provider, cache):
    if url in cache:
        return cache[url]
    thumb, ratio = "", 16 / 9
    try:
        api = ("https://vimeo.com/api/oembed.json?width=1280&url=" if provider == "vimeo"
               else "https://www.youtube.com/oembed?format=json&url=") + urllib.parse.quote(url, safe="")
        ctx = None
        try:
            import ssl, certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            pass
        with urllib.request.urlopen(api, timeout=10, context=ctx) as r:
            d = json.load(r)
        thumb = d.get("thumbnail_url", "")
        if provider == "vimeo" and thumb:
            thumb = re.sub(r"_\d+x\d+", "_1280", thumb)
        if d.get("width") and d.get("height"):
            ratio = d["width"] / d["height"]
        cache[url] = {"thumb": thumb, "ratio": round(ratio, 4)}
    except Exception as e:
        print(f"  (couldn't fetch thumbnail for {url}: {e})")
        return {"thumb": "", "ratio": round(ratio, 4)}
    return cache[url]


def read_kv(path):
    data = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if ":" in line and not line.strip().startswith("#"):
                k, v = line.split(":", 1)
                data[k.strip().lower()] = v.strip()
    return data


def read_captions(path):
    caps = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if ":" in line and not line.strip().startswith("#"):
                k, v = line.split(":", 1)
                caps[Path(k.strip()).stem.lower()] = v.strip()
    return caps


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "album"


def main():
    if not SRC.exists():
        SRC.mkdir()
        print("Created originals/ — put album folders with photos in it, then run again.")
        return
    stamp_file = OUT / ".settings"
    stamp = f"{MAX_SIDE}/{QUALITY}"
    rebuild = not stamp_file.exists() or stamp_file.read_text().strip() != stamp
    if rebuild and OUT.exists():
        print(f"Quality settings changed — rebuilding all photos at {MAX_SIDE}px, quality {QUALITY}…")
    try:
        cache = json.loads(CACHE_FILE.read_text())
    except Exception:
        cache = {}
    albums = []
    for folder in sorted(p for p in SRC.iterdir() if p.is_dir()):
        files = sorted(f for f in folder.iterdir() if f.suffix.lower() in EXTS)
        local_videos = sorted(f for f in folder.iterdir() if f.suffix.lower() in VIDEO_EXTS)
        links = read_videos(folder / "videos.txt")
        if not files and not links:
            continue
        info = read_kv(folder / "album.txt")
        caps = read_captions(folder / "captions.txt")
        slug = slugify(folder.name)
        outdir = OUT / slug
        outdir.mkdir(parents=True, exist_ok=True)
        photos = []  # (sort_key, item)
        for f in files:
            dest = outdir / (f.stem + ".jpg")
            if rebuild or not dest.exists() or dest.stat().st_mtime < f.stat().st_mtime:
                img = ImageOps.exif_transpose(Image.open(f)).convert("RGB")
                img.thumbnail((MAX_SIDE, MAX_SIDE))
                img.save(dest, "JPEG", quality=QUALITY, optimize=True, progressive=True)
                print("  made", dest.relative_to(ROOT))
            photos.append((f.name.lower(), {"src": dest.relative_to(ROOT).as_posix(),
                           "caption": caps.get(f.stem.lower(), "")}))
        linked = set()
        for i, (key, url) in enumerate(links):
            pv = parse_video(url)
            if not pv:
                print(f"  ! not a Vimeo/YouTube link: {url}")
                continue
            provider, embed = pv
            info_v = video_thumb(url, provider, cache)
            stem = Path(key).stem.lower()
            match = next((v for v in local_videos if v.stem.lower() == stem), None)
            sort_key = match.name.lower() if match else "~" + str(i).zfill(4)
            if match:
                linked.add(match.name)
            photos.append((sort_key, {"video": embed, "provider": provider, "url": url,
                                      "thumb": info_v["thumb"], "ratio": info_v["ratio"],
                                      "caption": caps.get(stem, "") or ("" if match else key)}))
        for v in local_videos:
            if v.name not in linked:
                print(f"  - {v.name} has no link yet (add it to videos.txt to show it)")
        photos = [it for _, it in sorted(photos, key=lambda t: t[0])]
        images = [p for p in photos if "src" in p]
        cover = images[0]["src"] if images else photos[0].get("thumb", "")
        if info.get("cover"):
            want = Path(info["cover"]).stem.lower()
            cover = next((p["src"] for p in images if Path(p["src"]).stem.lower() == want), cover)
        albums.append({
            "slug": slug,
            "title": info.get("title", folder.name),
            "place": info.get("place", ""),
            "date": info.get("date", ""),
            "note": info.get("note", ""),
            "cover": cover,
            "photos": photos,
        })
        nv = len(photos) - len(images)
        print(f"{folder.name}: {len(images)} photos" + (f", {nv} videos" if nv else ""))
    try:
        CACHE_FILE.write_text(json.dumps(cache, indent=1))
    except Exception:
        pass
    OUT.mkdir(exist_ok=True)
    stamp_file.write_text(stamp)
    js = "// generated by build_albums.py — edit album.txt / captions.txt instead\n"
    js += "window.ALBUMS = " + json.dumps(albums, ensure_ascii=False, indent=2) + ";\n"
    (ROOT / "albums.js").write_text(js, encoding="utf-8")
    print(f"albums.js written: {len(albums)} albums")


if __name__ == "__main__":
    main()
