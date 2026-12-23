# SlideGrab

> **Extract direct PDF, Google Drive, Slides, and lecture notes links from any YouTube video — plus a local slide-screenshot rebuilder.**

---

## Web App (Vercel)

Live at **[youtube-video-ppt.vercel.app](https://youtube-video-ppt.vercel.app)**

Paste any YouTube lecture URL (`youtube.com/watch?v=...`, `youtu.be/...`, `/live/...`, `/shorts/...`) and SlideGrab automatically:

- **Finds PDF & Notes links** in the video description (Google Drive files & folders, Google Slides/Docs, Dropbox, direct `.pdf`/`.pptx` links, and links labeled as notes/DPP/material/worksheets).
- **Unwraps shortened URLs** (`shorturl.at`, `bit.ly`, `tinyurl.com`, etc.) in parallel so you see the real destination before clicking.
- **Builds direct download links** for Google Drive files, Google Slides (PDF & PPTX export), Google Docs, and Dropbox shares.
- **Organizes chapters & timestamps** into clickable YouTube jump links.
- **Separates Telegram, app, and playlist links** cleanly with a full searchable description viewer.

### Deploying to Vercel
1. Connect this repository (`youtube-video-ppt`) on [Vercel](https://vercel.com).
2. Click **Deploy** — Vercel installs the lightweight `requirements.txt` (`Flask` + `requests`) and serves `api/index.py`.

---

## Local Slide-Screenshot Tool (CLI & Streamlit)

If a YouTube lecture has **no PDF/Drive link** in its description, you can still rebuild an image-based **PDF + 16:9 PPTX** from the video frames on your own computer:

```bash
# Install full dependencies (OpenCV, yt-dlp, Streamlit, etc.)
pip install -r requirements-full.txt

# Option A: Interactive Web UI (with thumbnail review grid)
streamlit run streamlit_app.py

# Option B: Command Line
python slidegrab.py "https://youtu.be/VIDEO_ID" --out ./output
```

### Local Output Structure
```
output/
├── slides/
│   ├── slide_001.png
│   └── ...
├── output.pdf             # Image-based PDF of extracted slides
├── output.pptx            # 16:9 PPTX with clickable timestamp speaker notes
├── timestamps.csv         # Slide numbers, timecodes, and YouTube links
└── checkpoint.json        # Resumable progress tracking
```

---

## Project Files

| File | Purpose |
|---|---|
| `api/index.py` | Vercel Flask web app (YouTube description PDF/notes extractor + modern UI) |
| `app.py` | Top-level entrypoint exposing `app`, `application`, and `handler` |
| `vercel.json` | Vercel Python serverless routing config |
| `requirements.txt` | Minimal dependencies for Vercel (`Flask`, `requests`) |
| `requirements-full.txt` | Full dependencies for local CLI / Streamlit slide extraction |
| `slidegrab.py` | Local CLI for frame-based slide extraction |
| `streamlit_app.py` | Local Streamlit UI for frame-based slide extraction |
| `config.py`, `downloader.py`, `region.py`, `detector.py`, `exporter.py` | Core local video extraction pipeline |
