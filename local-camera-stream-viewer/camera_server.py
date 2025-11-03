from flask import Flask, Response, request
import subprocess
import re
import time


app = Flask(__name__)

# !! Replace with your actual RTSP URL:
# Note: this URL pattern is for a Tapo CP200 camera by TP-Link
RTSP_URL = "rtsp://USERNAME:PASSWORD@DEVICE_IP_ADDRESS:DEVICE_PORT/stream1"

## NB: /stream2 is an alternate feed for this camera, with a lower bitrate, likely
#RTSP_URL = "rtsp://USERNAME:PASSWORD@DEVICE_IP_ADDRESS:DEVICE_PORT/stream2"


def generate_frames():
    # Launch FFmpeg with low-latency settings
    cmd = [
        "ffmpeg",
        "-rtsp_transport", "tcp",
        "-fflags", "nobuffer",           # Disable buffering
        "-flags", "low_delay",            # Low delay mode
        "-strict", "experimental",
        "-avioflags", "direct",           # Direct I/O
        "-fflags", "+genpts+discardcorrupt",  # Generate timestamps, discard corrupt frames
        "-i", RTSP_URL,
        "-f", "mjpeg",
        "-q:v", "5",                      # Lower quality = faster (5-10 range, higher = faster)
        "-vf", "scale=960:-1",            # Reduce resolution for old iPad
        "-r", "15",                       # Limit to 10 fps for smoother performance
        "pipe:1"
    ]

    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0  # No buffering
    )

    jpeg_pattern = re.compile(b'\xff\xd8.*?\xff\xd9', re.DOTALL)
    buffer = b""
    last_frame_time = time.time()
    frame_timeout = 2.0  # Drop frames older than 2 seconds

    print("FFmpeg started, waiting for frames...")

    while True:
        data = process.stdout.read(8192)  # Larger read chunks
        if not data:
            break

        buffer += data
        current_time = time.time()

        # If buffer gets too large, clear old data to prevent lag
        if len(buffer) > 500000:  # ~500KB
            print("Buffer overflow, clearing old frames...")
            buffer = buffer[-100000:]  # Keep only recent data

        # Search for complete JPEGs
        while True:
            match = jpeg_pattern.search(buffer)
            if not match:
                break

            jpg = match.group(0)
            buffer = buffer[match.end():]

            # Only yield if not too old (drop old frames for live feed)
            if current_time - last_frame_time < frame_timeout:
                last_frame_time = current_time
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n'
                       b'Cache-Control: no-cache, no-store, must-revalidate\r\n'
                       b'Pragma: no-cache\r\n'
                       b'Expires: 0\r\n\r\n' + jpg + b'\r\n')
            else:
                # Skip old frame
                last_frame_time = current_time


@app.route('/')
def index():
    return '''
<html>
<head>
<title>Camera Stream</title>
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<style>
* {
margin: 0;
padding: 0;
box-sizing: border-box;
}
html, body {
width: 100%;
height: 100%;
overflow: hidden;
}
body {
background: #000;
display: flex;
align-items: center;
justify-content: center;
}
img {
width: 100vw;
height: 100vh;
object-fit: contain;
image-rendering: -webkit-optimize-contrast;
}
</style>
</head>
<body>
<img src="/stream" alt="Camera Feed" />
</body>
</html>
'''

@app.route('/stream')
def stream():
    client_ip = request.remote_addr
    print(f"[CONNECT] Client connected from {client_ip}")

    def generate_with_disconnect():
        try:
            for frame in generate_frames():
                yield frame
        except GeneratorExit:
            print(f"[DISCONNECT] Client {client_ip} disconnected")
            raise
        except Exception as e:
            print(f"[ERROR] Stream error for {client_ip}: {e}")
            raise

    response = Response(
        generate_with_disconnect(),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )

    # Prevent any caching
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    response.headers['X-Accel-Buffering'] = 'no'  # Disable nginx buffering if present
    return response



if __name__ == "__main__":
    # Disable Flask's threaded mode for more predictable streaming
    app.run(host='0.0.0.0', port=5000, threaded=False)