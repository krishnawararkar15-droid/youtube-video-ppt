"""
SlideGrab Vercel Entrypoint: Exposes top-level 'app', 'application', and 'handler' variables.
For the interactive Streamlit UI with review grid, run:
    streamlit run streamlit_app.py
"""
# Import the pre-configured app (with catch-all routing already registered)
from api.index import app, application, handler, check_video, HTML_TEMPLATE

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
