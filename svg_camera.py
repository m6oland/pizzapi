from flask import Flask, Response
import time
from pathlib import Path
import cairosvg
import io
from PIL import Image

SVG_PATH = Path("/home/dadmin/Documents/python/dome_heatmap.svg")

app = Flask(__name__)

def generate_frames():
    while True:
        try:
            if SVG_PATH.exists():
                svg_data = SVG_PATH.read_text(encoding="utf-8")
                png_bytes = cairosvg.svg2png(bytestring=svg_data.encode("utf-8"))

                image = Image.open(io.BytesIO(png_bytes)).convert("RGB")
                buf = io.BytesIO()
                image.save(buf, format="JPEG", quality=85)
                jpg_bytes = buf.getvalue()

                yield (
                    b'--frame\r\n'
                    b'Content-Type: image/jpeg\r\n\r\n' + jpg_bytes + b'\r\n'
                )
        except Exception as e:
            print("Render error:", e)

        time.sleep(1)


@app.route('/snapshot')
def snapshot():
    try:
        svg_data = SVG_PATH.read_text(encoding="utf-8")
        png_bytes = cairosvg.svg2png(bytestring=svg_data.encode("utf-8"))

        image = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=85)

        return Response(buf.getvalue(), mimetype="image/jpeg")
    except Exception as e:
        return Response(f"snapshot error: {e}", status=500, mimetype="text/plain")


@app.route('/camera')
def camera():
    return Response(
        generate_frames(),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )


@app.route('/')
def index():
    return "SVG Camera running"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001)