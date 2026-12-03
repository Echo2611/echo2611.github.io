# Elena — photos

A tiny dark photo gallery. Albums by trip/place, click a photo to view it big
(arrow keys or swipe to flip through).

## Adding photos

1. Make a folder per album inside `originals/`, e.g. `originals/nikko/`
2. Drop your photos in it (full size is fine — originals are never uploaded)
3. Optional: add `album.txt` to the folder:

   ```
   title: Nikko & Kinugawa
   place: Tochigi
   date: 2026-10
   cover: IMG_0042.jpg
   note: Three days of waterfalls and onsen.
   ```

4. Optional: add `captions.txt`:

   ```
   IMG_0042.jpg: Kegon Falls in the morning
   IMG_0051.jpg: Shinkyo bridge
   ```

5. Run the build script, then push:

   ```bash
   python3 build_albums.py
   git add . && git commit -m "new photos" && git push
   ```

Newest albums (by `date`) show first.

## One-time setup

```bash
pip install pillow          # add pillow-heif too if you have iPhone .HEIC photos
```

Put the project on GitHub as a repo named `<your-username>.github.io`,
then in the repo go to **Settings → Pages → Deploy from branch → main / (root)**.
The site will be live at `https://<your-username>.github.io`.
