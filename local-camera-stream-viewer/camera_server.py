from flask import Flask, Response, request
import subprocess
import re
import time
import threading


app = Flask(__name__)


# !! Replace with your actual RTSP URL:
# Note: this URL pattern is for a Tapo CP200 camera by TP-Link
RTSP_URL = "rtsp://USERNAME:PASSWORD@DEVICE_IP_ADDRESS:DEVICE_PORT/stream1"

## NB: /stream2 is an alternate feed for this camera, with a lower bitrate, likely
#RTSP_URL = "rtsp://USERNAME:PASSWORD@DEVICE_IP_ADDRESS:DEVICE_PORT/stream2"


# Shared state for single FFmpeg process serving all clients
current_frame = None          # The latest frame, shared by all clients
frame_lock = threading.Lock()  # Protects current_frame
frame_ready = threading.Event()  # Signals when first frame arrives
ffmpeg_process = None
ffmpeg_thread = None
clients_lock = threading.Lock()


def cleanup_ffmpeg():
    """Forcefully terminate FFmpeg process if running"""
    global ffmpeg_process

    if ffmpeg_process is not None:
        print("[Cleanup] Terminating FFmpeg process...")
        try:
            ffmpeg_process.terminate()
            ffmpeg_process.wait(timeout=3)
        except:
            try:
                ffmpeg_process.kill()
                ffmpeg_process.wait(timeout=1)
            except:
                pass
        ffmpeg_process = None
        print("[Cleanup] FFmpeg terminated")


def ffmpeg_capture_loop():
    """Background thread that continuously captures frames from FFmpeg"""
    global current_frame, ffmpeg_process

    # CRITICAL: Clean up any existing process first
    cleanup_ffmpeg()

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

    ffmpeg_process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0  # No buffering
    )

    print(f"FFmpeg started (PID: {ffmpeg_process.pid}), waiting for frames...")

    jpeg_pattern = re.compile(b'\xff\xd8.*?\xff\xd9', re.DOTALL)
    buffer = b""


    while True:
        data = ffmpeg_process.stdout.read(8192)
        if not data:
            print("[FFmpeg] Stream ended")
            break

        buffer += data

        # Prevent buffer overflow
        if len(buffer) > 500000:
            print("[FFmpeg] Buffer overflow, clearing...")
            buffer = buffer[-100000:]

        # Extract complete JPEGs
        while True:
            match = jpeg_pattern.search(buffer)
            if not match:
                break

            jpg = match.group(0)
            buffer = buffer[match.end():]

            # Update shared frame (all clients will read this)
            with frame_lock:
                current_frame = jpg
                frame_ready.set()  # Signal that frames are available


def start_ffmpeg_if_needed():
    """Start FFmpeg thread if not already running"""
    global ffmpeg_thread

    with clients_lock:
        # Only start if not running or thread is dead
        if ffmpeg_thread is None or not ffmpeg_thread.is_alive():
            # Clean up any zombie process first
            cleanup_ffmpeg()

            # Reset the frame ready event
            frame_ready.clear()

            # Start new background thread
            ffmpeg_thread = threading.Thread(target=ffmpeg_capture_loop, daemon=True)
            ffmpeg_thread.start()
            print("[Server] FFmpeg capture thread started")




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

    # Ensure FFmpeg is running (only starts once)
    start_ffmpeg_if_needed()

    def generate_for_client():
        """Generate frames for this specific client from shared buffer"""
        try:
            # Wait for first frame to be available
            if not frame_ready.wait(timeout=10):
                print(f"[WARNING] No frames for {client_ip} after 10s")
                return

            last_frame = None

            while True:
                # Get current frame from shared buffer
                with frame_lock:
                    frame = current_frame

                # Only send if frame has changed (avoid sending duplicates)
                if frame and frame != last_frame:
                    last_frame = frame
                    yield (b'--frame\r\n'
                           b'Content-Type: image/jpeg\r\n'
                           b'Cache-Control: no-cache, no-store, must-revalidate\r\n'
                           b'Pragma: no-cache\r\n'
                           b'Expires: 0\r\n\r\n' + frame + b'\r\n')

                # Small delay to prevent busy-waiting
                time.sleep(0.01)

        except GeneratorExit:
            print(f"[DISCONNECT] Client {client_ip} disconnected")
            raise
        except Exception as e:
            print(f"[ERROR] Stream error for {client_ip}: {e}")
            raise


    response = Response(
        generate_for_client(),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )

    # Prevent any caching
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    response.headers['X-Accel-Buffering'] = 'no'  # Disable nginx buffering if present
    return response



if __name__ == "__main__":
    # threaded=True allows multiple simultaneous client connections
    app.run(host='0.0.0.0', port=5000, threaded=True)