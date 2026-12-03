#!/usr/bin/env python3
"""
Build the gallery from your original photos.

  originals/<album-folder>/*.jpg   <- put your full-size photos here (not uploaded)
  originals/<album-folder>/album.txt   (optional) title / place / date / cover / note
  originals/<album-folder>/captions.txt (optional) "IMG_0012.jpg: caption text"
  originals/<album-folder>/favorites.txt (optional) one file name per line -> homepage slideshow
  originals/<album-folder>/locations.txt (optional) "DSC04386.JPG: Fujikawa, Shizuoka" (place name or "lat, lon")
  originals/<album-folder>/videos.txt   (optional) "C0005.MP4: https://vimeo.com/123456789"
                                        (Vimeo or YouTube links; captions.txt works for videos too)

Run:   python3 build_albums.py
It makes web-sized copies in photos/<album-folder>/ and rewrites albums.js.
Needs Pillow:  pip install pillow      (HEIC from iPhone: pip install pillow-heif)
"""
import json, re, time, urllib.request, urllib.parse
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
GEO_CACHE_FILE = SRC / ".geo-cache.json"
THUMB_SIDE = 900     # grid thumbnails

CAMERA_NAMES = {
    "ILCE-6400": "Sony α6400",
    "DSC-RX100M7": "Sony RX100 VII",
    "DC-TZ99": "Panasonic Lumix TZ99",
}

# cameras whose clock is set wrong: their dates are hidden on the site
IGNORE_DATE_CAMERAS = {"Sony RX100 VII"}

# place names are only looked up inside these countries ("" = anywhere), e.g. "jp,co"
GEO_COUNTRIES = "jp"


def _ssl_ctx():
    try:
        import ssl, certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return None


def pretty_camera(make, model):
    make, model = (make or "").strip(), (model or "").strip()
    if not model:
        return ""
    if model in CAMERA_NAMES:
        return CAMERA_NAMES[model]
    m = make.split()[0].title() if make else ""
    if m.lower() == "apple" or not m or model.lower().startswith(m.lower()):
        return model
    return f"{m} {model}"


def _num(v):
    try:
        return float(v)
    except Exception:
        return None


def exif_info(img):
    """camera / lens / settings / date / gps from an opened PIL image"""
    try:
        ex = img.getexif()
    except Exception:
        return {}
    ifd = ex.get_ifd(0x8769)
    out = {}
    cam = pretty_camera(ex.get(271), ex.get(272))
    if cam:
        out["camera"] = cam
    lens = str(ifd.get(0xA434) or "").strip().strip("\x00")
    if lens and not re.match(r"^[\d.]+(-[\d.]+)?\s?mm", lens) and "iPhone" not in cam:
        out["lens"] = lens
    bits = []
    fl, fn, t, iso = _num(ifd.get(0x920A)), _num(ifd.get(0x829D)), _num(ifd.get(0x829A)), ifd.get(0x8827)
    if fl:
        bits.append(f"{fl:g}mm")
    if fn:
        bits.append(f"f/{fn:g}")
    if t:
        bits.append(f"1/{round(1 / t)}s" if t < 1 else f"{t:g}s")
    if isinstance(iso, (tuple, list)):
        iso = iso[0] if iso else None
    if iso:
        bits.append(f"ISO {iso}")
    if bits:
        out["settings"] = " · ".join(bits)
    dt = ifd.get(0x9003) or ex.get(306)
    if dt:
        m = re.match(r"(\d{4}):(\d\d):(\d\d)[ T](\d\d):(\d\d)", str(dt))
        if m:
            out["date"] = f"{m[1]}-{m[2]}-{m[3]}T{m[4]}:{m[5]}"
    g = ex.get_ifd(0x8825)
    try:
        if g.get(2) and g.get(4):
            dms = lambda v: float(v[0]) + float(v[1]) / 60 + float(v[2]) / 3600
            lat, lon = dms(g[2]), dms(g[4])
            if g.get(1) == "S":
                lat = -lat
            if g.get(3) == "W":
                lon = -lon
            out["gps"] = [round(lat, 3), round(lon, 3)]  # ~100 m, approximate on purpose
    except Exception:
        pass
    return out


def place_name(q):
    """'Fujikawa Bridge | 35.135, 138.623' -> 'Fujikawa Bridge'"""
    return (q or "").split("|")[0].strip()


def geocode(q, cache):
    """place name, 'lat, lon', or 'Name | lat, lon' -> [lat, lon] (approximate)"""
    q = (q or "").strip()
    if "|" in q:
        q = q.split("|", 1)[1].strip()
    if not q:
        return None
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", q)
    if m:
        return [round(float(m[1]), 3), round(float(m[2]), 3)]
    if q in cache:
        return cache[q]
    try:
        time.sleep(1.1)  # be polite to OpenStreetMap's free geocoder
        url = "https://nominatim.openstreetmap.org/search?format=json&limit=1&q=" + urllib.parse.quote(q)
        if GEO_COUNTRIES:
            url += "&countrycodes=" + GEO_COUNTRIES
        req = urllib.request.Request(url, headers={"User-Agent": "echo2611-photo-site/1.0"})
        with urllib.request.urlopen(req, timeout=15, context=_ssl_ctx()) as r:
            res = json.load(r)
        if res:
            cache[q] = [round(float(res[0]["lat"]), 3), round(float(res[0]["lon"]), 3)]
            print(f"  located '{q}'")
            return cache[q]
        print(f"  ! couldn't find '{q}' on the map — try a simpler name or 'lat, lon'")
    except Exception as e:
        print(f"  (couldn't look up '{q}': {e})")
    return None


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
        with urllib.request.urlopen(api, timeout=10, context=_ssl_ctx()) as r:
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
    try:
        geo_cache = json.loads(GEO_CACHE_FILE.read_text())
    except Exception:
        geo_cache = {}
    meta_file = OUT / ".meta.json"
    try:
        meta_cache = json.loads(meta_file.read_text())
    except Exception:
        meta_cache = {}
    albums = []
    for folder in sorted(p for p in SRC.iterdir() if p.is_dir()):
        files = sorted(f for f in folder.iterdir() if f.suffix.lower() in EXTS)
        local_videos = sorted(f for f in folder.iterdir() if f.suffix.lower() in VIDEO_EXTS)
        links = read_videos(folder / "videos.txt")
        if not files and not links:
            continue
        info = read_kv(folder / "album.txt")
        caps = read_captions(folder / "captions.txt")
        places = read_captions(folder / "locations.txt")  # same "file: text" format
        favs = set()
        fav_file = folder / "favorites.txt"
        if fav_file.exists():
            for line in fav_file.read_text(encoding="utf-8").splitlines():
                line = line.split("#", 1)[0].strip()
                if line:
                    favs.add(Path(line).stem.lower())
        album_place = info.get("location", "")
        album_ll = geocode(album_place, geo_cache)
        slug = slugify(folder.name)
        outdir = OUT / slug
        outdir.mkdir(parents=True, exist_ok=True)
        photos = []  # (sort_key, item)
        for f in files:
            dest = outdir / (f.stem + ".jpg")
            thumb = outdir / "thumbs" / (f.stem + ".jpg")
            key = dest.relative_to(ROOT).as_posix()
            fresh = rebuild or not dest.exists() or dest.stat().st_mtime < f.stat().st_mtime
            if fresh or not thumb.exists() or key not in meta_cache:
                src_img = Image.open(f)
                meta_cache[key] = exif_info(src_img)
                img = ImageOps.exif_transpose(src_img).convert("RGB")
                if fresh or not dest.exists():
                    big = img.copy()
                    big.thumbnail((MAX_SIDE, MAX_SIDE))
                    # saved without EXIF, so the web copies never carry GPS
                    big.save(dest, "JPEG", quality=QUALITY, optimize=True, progressive=True)
                    print("  made", key)
                thumb.parent.mkdir(exist_ok=True)
                img.thumbnail((THUMB_SIDE, THUMB_SIDE))
                img.save(thumb, "JPEG", quality=82, optimize=True, progressive=True)
            m = dict(meta_cache.get(key, {}))
            item = {"src": key, "thumb": thumb.relative_to(ROOT).as_posix(),
                    "caption": caps.get(f.stem.lower(), "")}
            if m.get("camera") in IGNORE_DATE_CAMERAS:
                m.pop("date", None)
            for k in ("camera", "lens", "settings", "date"):
                if m.get(k):
                    item[k] = m[k]
            if f.stem.lower() in favs:
                item["fav"] = True
            own = places.get(f.stem.lower(), "")
            ll = geocode(own, geo_cache) if own else (m.get("gps") or album_ll)
            if ll:
                item["ll"] = ll
                item["place"] = place_name(own or ("" if m.get("gps") and not album_place else album_place))
            photos.append((f.name.lower(), item))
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
            vitem = {"video": embed, "provider": provider, "url": url,
                     "thumb": info_v["thumb"], "ratio": info_v["ratio"],
                     "caption": caps.get(stem, "") or ("" if match or Path(key).suffix.lower() in VIDEO_EXTS else key)}
            own = places.get(stem, "")
            ll = geocode(own, geo_cache) if own else album_ll
            if ll:
                vitem["ll"], vitem["place"] = ll, place_name(own or album_place)
            photos.append((sort_key, vitem))
        for v in local_videos:
            if v.name not in linked:
                print(f"  - {v.name} has no link yet (add it to videos.txt to show it)")
        photos = [it for _, it in sorted(photos, key=lambda t: t[0])]
        images = [p for p in photos if "src" in p]
        cover = images[0]["thumb"] if images else photos[0].get("thumb", "")
        dates = sorted(p["date"] for p in images if p.get("date"))
        if info.get("cover"):
            want = Path(info["cover"]).stem.lower()
            cover = next((p["thumb"] for p in images if Path(p["src"]).stem.lower() == want), cover)
        albums.append({
            "slug": slug,
            "title": info.get("title", folder.name),
            "place": info.get("place", ""),
            "date": info.get("date", "") or (dates[0][:7] if dates else ""),
            "note": info.get("note", ""),
            "location": place_name(album_place),
            "cover": cover,
            "photos": photos,
        })
        nv = len(photos) - len(images)
        print(f"{folder.name}: {len(images)} photos" + (f", {nv} videos" if nv else ""))
    for fname, data in ((CACHE_FILE, cache), (GEO_CACHE_FILE, geo_cache)):
        try:
            fname.write_text(json.dumps(data, indent=1, ensure_ascii=False))
        except Exception:
            pass
    OUT.mkdir(exist_ok=True)
    # clean up web copies of photos (or whole albums) that were removed from originals/
    used = set()
    for al in albums:
        for ph in al["photos"]:
            for k in ("src", "thumb"):
                if ph.get(k) and not ph[k].startswith("http"):
                    used.add(ph[k])
    removed = 0
    for f in (sorted(OUT.rglob("*.jpg")) if used else []):  # never wipe everything if no albums were found
        if f.relative_to(ROOT).as_posix() not in used:
            f.unlink()
            removed += 1
            meta_cache.pop(f.relative_to(ROOT).as_posix(), None)
    for d in sorted((d for d in OUT.rglob("*") if d.is_dir()), key=lambda d: -len(d.parts)):
        if not any(d.iterdir()):
            d.rmdir()
    if removed:
        print(f"removed {removed} old web copies")
    stamp_file.write_text(stamp)
    meta_file.write_text(json.dumps(meta_cache, ensure_ascii=False))
    js = "// generated by build_albums.py — edit album.txt / captions.txt instead\n"
    js += "window.ALBUMS = " + json.dumps(albums, ensure_ascii=False, indent=2) + ";\n"
    (ROOT / "albums.js").write_text(js, encoding="utf-8")
    print(f"albums.js written: {len(albums)} albums")


if __name__ == "__main__":
    main()
