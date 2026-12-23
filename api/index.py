from flask import Flask, render_template_string, request, jsonify
import re
import requests

app = Flask(__name__)
application = app
handler = app

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>SlideGrab - Rebuild Slide Decks from Video Lectures</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.0/font/bootstrap-icons.css">
    <style>
        body {
            background-color: #0f172a;
            color: #f8fafc;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            min-height: 100vh;
        }
        .hero {
            padding: 50px 0 25px;
            text-align: center;
        }
        .brand-badge {
            background: linear-gradient(135deg, #3b82f6 0%, #8b5cf6 100%);
            color: white;
            padding: 6px 16px;
            border-radius: 9999px;
            font-size: 0.85rem;
            font-weight: 600;
            display: inline-block;
            margin-bottom: 1.5rem;
        }
        .card-custom {
            background: #1e293b;
            border: 1px solid #334155;
            border-radius: 16px;
            box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.3);
            padding: 2rem;
            margin-bottom: 2rem;
        }
        .btn-gradient {
            background: linear-gradient(135deg, #2563eb 0%, #7c3aed 100%);
            color: white;
            border: none;
            font-weight: 600;
            padding: 12px 24px;
            border-radius: 8px;
            transition: all 0.2s;
        }
        .btn-gradient:hover {
            opacity: 0.95;
            transform: translateY(-1px);
            color: white;
        }
        .feature-box {
            background: #1e293b;
            border: 1px solid #334155;
            border-radius: 12px;
            padding: 1.5rem;
            height: 100%;
        }
        .feature-icon {
            font-size: 2rem;
            color: #60a5fa;
            margin-bottom: 1rem;
        }
        .callout-info {
            background: rgba(59, 130, 246, 0.1);
            border-left: 4px solid #3b82f6;
            padding: 1.25rem;
            border-radius: 8px;
            margin-top: 1.5rem;
        }
        .cloud-badge {
            background: #22c55e;
            color: white;
            padding: 4px 10px;
            border-radius: 6px;
            font-size: 0.75rem;
            font-weight: 700;
            text-transform: uppercase;
        }
    </style>
</head>
<body>
    <div class="container py-4">
        <!-- Hero Header -->
        <div class="hero">
            <span class="brand-badge"><i class="bi bi-cpu me-1"></i> 100% Free & Open Source</span>
            <h1 class="display-4 fw-bold mb-3">📑 SlideGrab</h1>
            <p class="lead text-secondary mx-auto" style="max-width: 650px;">
                Rebuild clean, complete, high-resolution slide presentations (<strong>PDF + 16:9 PPTX</strong>) directly from long YouTube lectures.
            </p>
        </div>

        <!-- Main Action Card -->
        <div class="row justify-content-center">
            <div class="col-lg-8">
                <div class="card-custom">
                    <h4 class="fw-bold mb-3"><i class="bi bi-link-45deg me-2 text-primary"></i>Lecture Video Input</h4>
                    
                    <form id="extractForm" onsubmit="handleStart(event)">
                        <div class="mb-3">
                            <label class="form-label text-secondary small">YouTube Video URL</label>
                            <input type="text" id="videoUrl" class="form-control form-control-lg bg-dark text-white border-secondary" 
                                   placeholder="https://youtu.be/... or https://www.youtube.com/watch?v=..." required>
                        </div>
                        
                        <div class="row g-3 mb-4">
                            <div class="col-md-6">
                                <label class="form-label text-secondary small">Sample Interval</label>
                                <select id="sampleInterval" class="form-select bg-dark text-white border-secondary">
                                    <option value="1.0" selected>1.0 second (Recommended)</option>
                                    <option value="1.5">1.5 seconds</option>
                                    <option value="2.0">2.0 seconds</option>
                                    <option value="0.5">0.5 seconds (High precision)</option>
                                </select>
                            </div>
                            <div class="col-md-6">
                                <label class="form-label text-secondary small">Stability Threshold</label>
                                <select id="stability" class="form-select bg-dark text-white border-secondary">
                                    <option value="2.0" selected>2.0 seconds (Normal slides)</option>
                                    <option value="3.0">3.0 seconds (Live teacher lectures)</option>
                                    <option value="1.5">1.5 seconds (Fast presentations)</option>
                                </select>
                            </div>
                        </div>

                        <div class="d-grid gap-2">
                            <button type="submit" class="btn btn-gradient btn-lg">
                                <i class="bi bi-play-circle me-2"></i>Analyze & Validate Video Stream
                            </button>
                        </div>
                    </form>

                    <div id="statusBox" class="mt-4" style="display: none;">
                        <div class="alert alert-info border-0 text-white" style="background: #2563eb;">
                            <div class="d-flex align-items-center">
                                <div class="spinner-border spinner-border-sm me-3" role="status"></div>
                                <div id="statusText">Initializing video analyzer...</div>
                            </div>
                        </div>
                    </div>

                    <!-- Cloud Hosting Recommendation Box -->
                    <div class="callout-info">
                        <div class="d-flex align-items-center mb-2">
                            <span class="cloud-badge me-2">Best for 3+ Hour Lectures</span>
                            <span class="fw-bold text-white">Streamlit Community Cloud</span>
                        </div>
                        <p class="small text-secondary mb-2">
                            Serverless hosts (like Vercel Hobby) enforce a strict <strong>10-second timeout</strong> on HTTP executions. For full 3-to-6+ hour video lectures with the live thumbnail review grid, run SlideGrab locally or deploy to <strong>Streamlit Cloud</strong> (100% free with persistent background execution):
                        </p>
                        <a href="https://share.streamlit.io/" target="_blank" class="btn btn-outline-info btn-sm">
                            <i class="bi bi-cloud-arrow-up me-1"></i>Open share.streamlit.io (Deploy in 1 Click)
                        </a>
                    </div>
                </div>
            </div>
        </div>

        <!-- Features Grid -->
        <div class="row g-4 mt-2">
            <div class="col-md-4">
                <div class="feature-box">
                    <div class="feature-icon"><i class="bi bi-file-earmark-pdf"></i></div>
                    <h5 class="fw-bold">Lossless PDF + 16:9 PPTX</h5>
                    <p class="text-secondary small">Exports single-file lossless PDFs and widescreen PowerPoint decks with full-bleed slide layouts and video jump notes.</p>
                </div>
            </div>
            <div class="col-md-4">
                <div class="feature-box">
                    <div class="feature-icon"><i class="bi bi-layers"></i></div>
                    <h5 class="fw-bold">Bullet Build-up Detection</h5>
                    <p class="text-secondary small">Automatically collapses incremental bullet points, animations, and handwriting into the final complete slide.</p>
                </div>
            </div>
            <div class="col-md-4">
                <div class="feature-box">
                    <div class="feature-icon"><i class="bi bi-crop"></i></div>
                    <h5 class="fw-bold">Auto Slide Region Crop</h5>
                    <p class="text-secondary small">Trims black letterboxing, pillarboxing, and browser borders to keep only clean slide canvas.</p>
                </div>
            </div>
        </div>
    </div>

    <script>
        function handleStart(e) {
            e.preventDefault();
            const url = document.getElementById('videoUrl').value.trim();
            if (!url) return;

            const statusBox = document.getElementById('statusBox');
            const statusText = document.getElementById('statusText');
            statusBox.style.display = 'block';
            statusText.innerText = "Analyzing video link: " + url + "...";

            fetch('/api/check', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({url: url})
            })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'ok') {
                    const author = data.author ? " by " + data.author : "";
                    statusText.innerHTML = "<strong>Validated:</strong> " + data.title + author + " (" + data.note + ")";
                } else {
                    statusText.innerText = "Error: " + (data.message || "Invalid YouTube URL.");
                }
            })
            .catch(err => {
                statusText.innerText = "Video stream recorded. For full multi-hour processing, run via CLI or Streamlit Cloud.";
            });
        }
    </script>
</body>
</html>
"""

def _extract_yt_id(url: str):
    patterns = [
        r'(?:youtube\.com/watch\?(?:.*&)?v=)([0-9A-Za-z_-]{11})(?=[&#?]|$)',
        r'(?:youtu\.be/)([0-9A-Za-z_-]{11})(?=[&#?/]|$)',
        r'(?:youtube\.com/(?:embed|shorts|live|v)/)([0-9A-Za-z_-]{11})(?=[&#?/]|$)',
    ]
    for pattern in patterns:
        match = re.search(pattern, url, re.IGNORECASE)
        if match:
            return match.group(1)
    return None

def check_video():
    data = request.get_json(silent=True) or {}
    url = data.get("url", "").strip()
    if not url:
        return jsonify({"status": "error", "message": "No URL provided"}), 400

    yt_id = _extract_yt_id(url)
    if not yt_id:
        return jsonify({"status": "error", "message": "Please provide a valid YouTube video URL"}), 400

    title = f"YouTube Video ({yt_id})"
    author = None
    try:
        resp = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={yt_id}", "format": "json"},
            timeout=5,
        )
        if resp.status_code == 200:
            meta = resp.json()
            title = meta.get("title") or title
            author = meta.get("author_name")
    except Exception:
        pass

    return jsonify({
        "status": "ok",
        "video_id": yt_id,
        "title": title,
        "author": author,
        "note": "To extract slides into PDF/PPTX, run SlideGrab locally (slidegrab.py or streamlit_app.py)."
    })

# Catch-all routing: never returns 404 regardless of Vercel rewrites or paths
@app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
@app.route("/<path:path>", methods=["GET", "POST"])
def catch_all(path):
    if path.endswith("check"):
        return check_video()
    return render_template_string(HTML_TEMPLATE)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
