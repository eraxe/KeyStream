#!/usr/bin/env python
import asyncio
import yaml
import subprocess
import logging
import signal
from pathlib import Path
from evdev import InputDevice, UInput, ecodes as e, list_devices

# --- Configuration ---
def get_active_user_home():
    """Finds the home directory of the active graphical session user."""
    try:
        # Ask systemd's logind for the active session, then get the user
        cmd = "loginctl show-session $(loginctl list-sessions --no-legend | awk '{print $1}') -p Name | cut -d'=' -f2"
        user = subprocess.check_output(cmd, shell=True, text=True).strip()
        if user:
            return Path(f"/home/{user}")
    except Exception as e:
        logging.error(f"Could not determine active user: {e}")
    # Fallback if the above fails
    return None

USER_HOME = get_active_user_home()
CONFIG_PATH = USER_HOME / ".config/keystream/config.yaml" if USER_HOME else None
LOG_PATH = "/var/log/keystreamd.log"
# (The rest of the constants like KEYCODE_MAP remain the same)
KEYCODE_MAP = {
    ' ': e.KEY_SPACE, 'a': e.KEY_A, 'b': e.KEY_B, 'c': e.KEY_C, 'd': e.KEY_D, 'e': e.KEY_E, 'f': e.KEY_F,
    'g': e.KEY_G, 'h': e.KEY_H, 'i': e.KEY_I, 'j': e.KEY_J, 'k': e.KEY_K, 'l': e.KEY_L, 'm': e.KEY_M,
    'n': e.KEY_N, 'o': e.KEY_O, 'p': e.KEY_P, 'q': e.KEY_Q, 'r': e.KEY_R, 's': e.KEY_S, 't': e.KEY_T,
    'u': e.KEY_U, 'v': e.KEY_V, 'w': e.KEY_W, 'x': e.KEY_X, 'y': e.KEY_Y, 'z': e.KEY_Z,
    '1': e.KEY_1, '2': e.KEY_2, '3': e.KEY_3, '4': e.KEY_4, '5': e.KEY_5, '6': e.KEY_6, '7': e.KEY_7,
    '8': e.KEY_8, '9': e.KEY_9, '0': e.KEY_0, '\n': e.KEY_ENTER, '-': e.KEY_MINUS, '=': e.KEY_EQUAL,
    '[': e.KEY_LEFTBRACE, ']': e.KEY_RIGHTBRACE, ';': e.KEY_SEMICOLON, "'": e.KEY_APOSTROPHE,
    '`': e.KEY_GRAVE, '\\': e.KEY_BACKSLASH, ',': e.KEY_COMMA, '.': e.KEY_DOT, '/': e.KEY_SLASH
}
SHIFT_MAP = {
    '!': '1', '@': '2', '#': '3', '$': '4', '%': '5', '^': '6', '&': '7', '*': '8', '(': '9', ')': '0',
    '_': '-', '+': '=', '{': '[', '}': ']', ':': ';', '"': "'", '~': '`', '|': '\\', '<': ',', '>': '.',
    '?': '/'
}

# --- Logging Setup ---
logging.basicConfig(level=logging.INFO, filename=LOG_PATH, filemode='w',
                    format='%(asctime)s - %(levelname)s - %(message)s')

class KeystreamDaemon:
    def __init__(self):
        self.config = None
        self.active_tasks = []
        self.main_loop_task = None
        self.load_config()

    def load_config(self):
        logging.info(f"Attempting to load configuration from {CONFIG_PATH}...")
        try:
            with open(CONFIG_PATH, 'r') as f:
                self.config = yaml.safe_load(f)
            if not self.config or 'bindings' not in self.config:
                self.config = {'devices': [], 'bindings': []}
                logging.warning("Config file is empty or invalid. Using default.")
        except FileNotFoundError:
            logging.error(f"Configuration file not found. Daemon is idle.")
            self.config = {'devices': [], 'bindings': []}
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(CONFIG_PATH, 'w') as f:
                yaml.dump(self.config, f)

    # ... get_device_paths, _type_text, _run_command methods are unchanged ...
    def get_device_paths(self):
        target_ids = self.config.get('devices', [])
        if not target_ids: return []
        all_devices = [InputDevice(path) for path in list_devices()]
        device_paths = []
        if '*' in target_ids:
            logging.info("Monitoring all non-virtual input devices.")
            for dev in all_devices:
                if 'virtual' not in dev.name.lower() and 'keystream' not in dev.name.lower():
                    device_paths.append(dev.path)
            return device_paths
        dev_id_map = {dev.path.split('by-id/')[1]: dev.path for dev in all_devices if 'by-id/' in dev.path}
        for dev_id in target_ids:
            if dev_id in dev_id_map: device_paths.append(dev_id_map[dev_id])
            else: logging.warning(f"Device ID '{dev_id}' not found.")
        return device_paths
    
    def _type_text(self, text, enter):
        capabilities = {e.EV_KEY: list(KEYCODE_MAP.values()) + [e.KEY_LEFTSHIFT, e.KEY_ENTER]}
        with UInput(capabilities, name='keystream-virtual-keyboard') as ui:
            for char in text:
                shifted = char.isupper() or char in SHIFT_MAP
                if shifted: ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 1)
                keycode = KEYCODE_MAP.get(char.lower())
                if keycode:
                    ui.write(e.EV_KEY, keycode, 1)
                    ui.write(e.EV_KEY, keycode, 0)
                if shifted: ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 0)
                ui.syn()
                asyncio.sleep(0.01)
            if enter:
                ui.write(e.EV_KEY, e.KEY_ENTER, 1)
                ui.write(e.EV_KEY, e.KEY_ENTER, 0)
                ui.syn()

    def _run_command(self, command):
        logging.info(f"Executing command: {command}")
        subprocess.Popen(command, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        
    async def _monitor_device(self, device_path, stop_event):
        # (This function is mostly the same but now accepts a `stop_event`)
        try:
            device = InputDevice(device_path)
            device.grab()
            logging.info(f"Successfully monitoring: {device.name}")
        except Exception as err:
            logging.error(f"Failed to grab device {device_path}: {err}")
            return
        
        active_keys, sequence, sequence_timer = set(), [], None
        async def reset_sequence(): nonlocal sequence; sequence = []

        try:
            while not stop_event.is_set():
                async for event in device.async_read_loop():
                    if stop_event.is_set(): break
                    if event.type != e.EV_KEY: continue
                    key_name = e.KEY.get(event.code, 'UNKNOWN').replace('KEY_', '').lower()
                    
                    if event.value in [1, 2]: # Press or repeat
                        active_keys.add(key_name)
                        combo_str = '+'.join(sorted(list(active_keys)))
                        for b in self.config['bindings']:
                            if b.get('enabled') and b['combo'] == combo_str and 'exec' in b['action']: self._run_command(b['action']['exec'])
                            elif b.get('enabled') and b['combo'] == combo_str and 'content' in b['action']: await self._type_text(b['action']['content'], b['action'].get('enter'))
                    elif event.value == 0: # Release
                        if key_name in active_keys: active_keys.remove(key_name)

                    if event.value == 1:
                        if sequence_timer: sequence_timer.cancel()
                        sequence.append(key_name)
                        seq_str = ','.join(sequence)
                        for b in self.config['bindings']:
                            if b.get('enabled') and b['combo'] == seq_str:
                                if 'exec' in b['action']: self._run_command(b['action']['exec'])
                                elif 'content' in b['action']: await self._type_text(b['action']['content'], b['action'].get('enter'))
                                sequence = []
                                break
                        sequence_timer = asyncio.get_running_loop().call_later(1.5, lambda: asyncio.create_task(reset_sequence()))
        except (OSError, Exception) as err:
            logging.error(f"Error on {device_path}: {err}")
        finally:
            logging.info(f"Stopping monitoring on {device.name}")
            device.ungrab()

    def start_monitoring(self):
        # Stop existing tasks before starting new ones
        self.stop_monitoring()
        stop_event = asyncio.Event()
        device_paths = self.get_device_paths()
        
        if not device_paths:
            logging.info("No devices to monitor.")
            return
            
        for path in device_paths:
            task = asyncio.create_task(self._monitor_device(path, stop_event))
            self.active_tasks.append(task)
        self.active_tasks.append(stop_event) # Store event to signal stop

    def stop_monitoring(self):
        if not self.active_tasks: return
        stop_event = self.active_tasks[-1]
        stop_event.set() # Signal all monitoring tasks to stop
        for task in self.active_tasks[:-1]:
            task.cancel()
        self.active_tasks = []

    def reload(self, *args):
        logging.info("Reload signal received. Reloading configuration.")
        self.load_config()
        self.start_monitoring()

    def stop(self, *args):
        logging.info("Stop signal received. Shutting down.")
        self.stop_monitoring()
        if self.main_loop_task:
            self.main_loop_task.cancel()

    async def run_forever(self):
        logging.info("Keystream daemon started. Awaiting signals.")
        self.start_monitoring()
        while True:
            await asyncio.sleep(3600) # Sleep for a long time until a signal arrives

async def main():
    daemon = KeystreamDaemon()
    loop = asyncio.get_running_loop()
    
    # Register signal handlers
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, daemon.stop)
    loop.add_signal_handler(signal.SIGHUP, daemon.reload)

    daemon.main_loop_task = asyncio.create_task(daemon.run_forever())
    try:
        await daemon.main_loop_task
    except asyncio.CancelledError:
        logging.info("Main loop cancelled. Daemon is shutting down.")

if __name__ == "__main__":
    if Path.home().name != 'root':
        print("This script must be run as root to access input devices.")
        exit(1)
    
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info("Daemon stopped by user.")
