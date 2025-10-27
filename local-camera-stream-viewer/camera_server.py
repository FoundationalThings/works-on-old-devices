from flask import Flask, Response
import subprocess

app = Flask(__name__)

# ⚠️ Replace with your actual RTSP URL:
# Note: this URL pattern is for a Tapo CP200 camera by TP-Link
RTSP_URL = "rtsp://USERNAME:PASSWORD@DEVICE_IP_ADDRESS:DEVICE_PORT/stream1"


import subprocess
import re

def generate_frames():
    # Launch FFmpeg to grab and transcode the RTSP stream
    cmd = [
        "ffmpeg",
        "-rtsp_transport", "tcp",
        "-i", RTSP_URL,
        "-f", "mjpeg",
        "-q:v", "5",
        "pipe:1"
    ]

    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=10**6)

    jpeg_pattern = re.compile(b'\xff\xd8.*?\xff\xd9', re.DOTALL)  # find JPEG start/end markers
    buffer = b""

    print("FFmpeg started, waiting for frames...")

    while True:
        data = process.stdout.read(4096)
        if not data:
            break

        buffer += data

        # Search for complete JPEGs
        while True:
            match = jpeg_pattern.search(buffer)
            if not match:
                break
            jpg = match.group(0)
            buffer = buffer[match.end():]

            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + jpg + b'\r\n')



@app.route('/')
def index():
    return Response(generate_frames(),
                    mimetype='multipart/x-mixed-replace; boundary=frame')


## This route makes it possible to view the stream using iOS 9 Safari browser
## -- URL in browser:  http://<your-mac-ip>:5000/viewer
@app.route('/viewer')
def viewer():
    return '''
    <html>
    <head>
        <title>Tapo Camera Feed</title>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            body {
                background: #000;
                margin: 0;
                padding: 0;
                display: flex;
                align-items: center;
                justify-content: center;
                height: 100vh;
            }
            img {
                max-width: 100%;
                height: auto;
                object-fit: contain;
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
    return Response(generate_frames(),
                    mimetype='multipart/x-mixed-replace; boundary=frame')




if __name__ == "__main__":
    app.run(host='0.0.0.0', port=5000)
