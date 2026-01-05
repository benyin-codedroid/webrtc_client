import grpc
import cv2
import numpy as np
import os
import threading
import queue
import emulator_controller_pb2
import emulator_controller_pb2_grpc

# --- Configuration ---
WINDOW_NAME = "Android Remote Control (8554)"
TARGET = 'localhost:8554'
# Requested stream width (for smoothness, 540 or 720 is recommended)
STREAM_WIDTH = 540
STREAM_HEIGHT = 960

# Global variables
frame_queue = queue.Queue(maxsize=2)
stop_event = threading.Event()
# Used to record real device dimensions for coordinate conversion
real_device_width = 0
real_device_height = 0


def get_auth_token():
    token_path = os.path.expanduser("~/.emulator_console_auth_token")
    try:
        with open(token_path, 'r') as f:
            return f.read().strip()
    except:
        return None


# --- Mouse Event Handling ---
def on_mouse_event(event, x, y, flags, stub):
    """
    OpenCV mouse callback function
    """
    global real_device_width, real_device_height

    # If real dimensions are not obtained yet, or point is outside window, ignore
    if real_device_width == 0: return

    # 1. Coordinate conversion: Window coordinates -> Real device coordinates
    # Formula: Real X = Click X * (Real Width / Window Width)
    scale_x = real_device_width / STREAM_WIDTH
    scale_y = real_device_height / STREAM_HEIGHT

    target_x = int(x * scale_x)
    target_y = int(y * scale_y)

    # 2. Construct touch event
    # pressure: 1 = Down/Move, 0 = Up
    try:
        if event == cv2.EVENT_LBUTTONDOWN:
            # Down
            t = emulator_controller_pb2.Touch(x=target_x, y=target_y, pressure=1)
            stub.sendTouch(t)
        elif event == cv2.EVENT_MOUSEMOVE and (flags & cv2.EVENT_FLAG_LBUTTON):
            # Drag (Move while pressed)
            t = emulator_controller_pb2.Touch(x=target_x, y=target_y, pressure=1)
            stub.sendTouch(t)
        elif event == cv2.EVENT_LBUTTONUP:
            # Up
            t = emulator_controller_pb2.Touch(x=target_x, y=target_y, pressure=0)
            stub.sendTouch(t)

    except grpc.RpcError:
        pass  # Ignore minor network jitter errors


# --- Video Stream Receiving Thread ---
def receive_stream_thread(stub, metadata):
    global real_device_width, real_device_height

    request = emulator_controller_pb2.ImageFormat(
        format=emulator_controller_pb2.ImageFormat.PNG,
        width=STREAM_WIDTH,
        height=STREAM_HEIGHT
    )

    try:
        response_stream = stub.streamScreenshot(request, metadata=metadata)
        for response in response_stream:
            if stop_event.is_set(): break

            # Update real device dimensions (update on first packet received)
            # The Image message in the Proto file contains original dimensions, even if the image is scaled down
            if real_device_width == 0 and response.width > 0:
                # Note: response.width here is the width in the image format,
                # some emulator versions return the width after screenshot, some return the original width.
                # To be safe, we assume the emulator is 1080x1920 (or you can call getStatus to get it first)
                # Simple handling: If response.width is different from request.width, scaling occurred
                # Here we dynamically get the "logical" dimensions of the current frame, but usually we need to know the "physical" dimensions.
                # *Important Correction*: Usually the header returned by gRPC does not carry physical dimensions.
                # For demonstration purposes, we assume the physical device is 1080x1920.
                # If your emulator is different, please manually modify the values below, or write getStatus logic to check.
                real_device_width = 1080
                real_device_height = 1920
                print(f"🖥️  Device physical dimensions calibrated to: {real_device_width}x{real_device_height}")

            if response.image:
                if frame_queue.full():
                    try:
                        frame_queue.get_nowait()
                    except queue.Empty:
                        pass
                frame_queue.put(response.image)

    except Exception as e:
        print(f"Network thread disconnected: {e}")


# --- Main Program ---
def run():
    token = get_auth_token()
    metadata = [('authorization', f'Bearer {token}')] if token else []

    # Configure gRPC
    options = [('grpc.max_receive_message_length', 20 * 1024 * 1024)]
    channel = grpc.insecure_channel(TARGET, options=options)
    stub = emulator_controller_pb2_grpc.EmulatorControllerStub(channel)

    # Start receiving thread
    t = threading.Thread(target=receive_stream_thread, args=(stub, metadata))
    t.daemon = True
    t.start()

    print(f"🚀 Interactive mode started: {WINDOW_NAME}")
    print("🖱️  Supports mouse click and drag")
    print("⌨️  Shortcuts: ESC=Back, H=Home, Q=Quit")

    # Create window
    cv2.namedWindow(WINDOW_NAME)

    # Register mouse callback (use lambda to pass stub)
    cv2.setMouseCallback(WINDOW_NAME, lambda event, x, y, flags, param: on_mouse_event(event, x, y, flags, stub))

    while True:
        try:
            image_bytes = frame_queue.get(timeout=0.1)
            nparr = np.frombuffer(image_bytes, np.uint8)
            img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

            if img is not None:
                cv2.imshow(WINDOW_NAME, img)

            # Keyboard control
            key = cv2.waitKey(1) & 0xFF

            if key == ord('q'):
                break
            elif key == 27:  # ESC Key
                print("Sending: Back")
                stub.sendKey(emulator_controller_pb2.KeyboardEvent(key="GoBack"))
            elif key == ord('h'):  # H Key
                print("Sending: Home")
                stub.sendKey(emulator_controller_pb2.KeyboardEvent(key="GoHome"))
            # You can add more, e.g., F2 -> Menu, etc.

        except queue.Empty:
            pass
        except KeyboardInterrupt:
            break

    stop_event.set()
    cv2.destroyAllWindows()
    channel.close()


if __name__ == '__main__':
    run()