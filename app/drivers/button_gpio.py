import threading
import time
import os
import select
from typing import Callable, Optional

# Try to import our ioctl driver
GPIO_AVAILABLE = False
try:
    from app.drivers.gpio_ioctl import (
        GpioChip,
        GPIOHANDLE_REQUEST_INPUT,
        GPIOHANDLE_REQUEST_BIAS_PULL_UP,
        GPIOEVENT_REQUEST_BOTH_EDGES,
        GPIOEVENT_EVENT_FALLING_EDGE,
        GPIOEVENT_EVENT_RISING_EDGE,
    )

    if os.path.exists("/dev/gpiochip0"):
        GPIO_AVAILABLE = True
except Exception:
    pass


class ButtonDriver:
    """
    Driver for a momentary push button connected to GPIO.
    Uses edge detection for press and release.
    Supports:
      - Short press (< 3 seconds)
      - Long press (3-15 seconds) - triggers ON RELEASE
      - Factory reset (15+ seconds) - triggers WHILE HOLDING
    """

    def __init__(self, pin: int = 18):
        self.pin = pin
        self.callback = None
        self.long_press_callback = None
        self.long_press_ready_callback = None
        self.factory_reset_callback = None
        self.long_press_duration = 3.0  # 3 seconds for long press (Quick Actions / cancel print)
        self.factory_reset_duration = 15.0  # 15 seconds for factory reset
        self.release_debounce_seconds = 0.12  # Require stable release before ending a hold
        self.monitoring = False
        self.monitor_thread = None
        self.hold_check_thread = None
        self.gpio_available = GPIO_AVAILABLE
        self._initialization_failed = False
        self.is_pressed = False
        self.press_start_time = None
        self.triggered_actions = (
            set()
        )  # Track which hold actions have fired for this press
        self.last_release_time = 0  # Track last button release for cooldown
        # self.cooldown_period = 0.05  # REMOVED: 50ms cooldown after release to prevent double-triggers
        self.last_callback_time = 0  # Track when callback was last called
        # self.callback_cooldown = 0.15  # REMOVED: 150ms minimum between callbacks to prevent rapid-fire
        self._release_candidate_since = None

        self.chip = None
        self.event_handle = None

        if not self.gpio_available:
            return

        # Retry logic for GPIO initialization (handles "device busy" after service restart)
        max_retries = 10
        retry_delay = 2.0

        for attempt in range(max_retries):
            try:
                self.chip = GpioChip("/dev/gpiochip0")

                handle_flags = (
                    GPIOHANDLE_REQUEST_INPUT | GPIOHANDLE_REQUEST_BIAS_PULL_UP
                )
                event_flags = GPIOEVENT_REQUEST_BOTH_EDGES

                self.event_handle = self.chip.request_event(
                    self.pin, handle_flags, event_flags, label="button"
                )

                # Start monitoring thread
                self.monitoring = True
                self.monitor_thread = threading.Thread(
                    target=self._monitor_loop, daemon=True
                )
                self.monitor_thread.start()

                # Start hold checker thread
                self.hold_check_thread = threading.Thread(
                    target=self._hold_check_loop, daemon=True
                )
                self.hold_check_thread.start()
                return

            except OSError as e:
                if e.errno == 16 and attempt < max_retries - 1:  # EBUSY
                    time.sleep(retry_delay)
                    if self.chip:
                        self.chip.close()
                        self.chip = None
                else:
                    self._initialization_failed = True
                    self.gpio_available = False
                    self.cleanup()
                    self._schedule_background_reinit()
                    return
            except Exception:
                self._initialization_failed = True
                self.gpio_available = False
                self.cleanup()
                self._schedule_background_reinit()
                return

    def _schedule_background_reinit(self):
        """Schedule a background thread to retry GPIO initialization."""

        def retry_init():
            retry_interval = 30
            max_bg_retries = 10

            for attempt in range(max_bg_retries):
                time.sleep(retry_interval)

                try:
                    # Close existing chip if it exists (but don't call full cleanup)
                    if self.chip:
                        try:
                            self.chip.close()
                        except Exception:
                            pass
                        self.chip = None
                    
                    self.chip = GpioChip("/dev/gpiochip0")
                    handle_flags = (
                        GPIOHANDLE_REQUEST_INPUT | GPIOHANDLE_REQUEST_BIAS_PULL_UP
                    )
                    event_flags = GPIOEVENT_REQUEST_BOTH_EDGES

                    self.event_handle = self.chip.request_event(
                        self.pin, handle_flags, event_flags, label="button"
                    )

                    self.gpio_available = True
                    self._initialization_failed = False
                    self.monitoring = True
                    self.monitor_thread = threading.Thread(
                        target=self._monitor_loop, daemon=True
                    )
                    self.monitor_thread.start()

                    self.hold_check_thread = threading.Thread(
                        target=self._hold_check_loop, daemon=True
                    )
                    self.hold_check_thread.start()
                    return

                except Exception:
                    if self.chip:
                        try:
                            self.chip.close()
                        except Exception:
                            pass
                        self.chip = None

        bg_thread = threading.Thread(target=retry_init, daemon=True)
        bg_thread.start()

    def _hold_check_loop(self):
        """Periodically check if button is held down long enough to trigger actions."""
        while self.monitoring:
            time.sleep(0.1)  # Check every 100ms

            if self.is_pressed and self.press_start_time:
                if self._release_is_stable(time.time()):
                    self._handle_release(time.time())
                    continue

                duration = time.time() - self.press_start_time

                # Mark that we have reached the long press threshold (3s)
                # But don't trigger callback yet - wait for release
                if (
                    duration >= self.long_press_duration
                    and "long_press_threshold" not in self.triggered_actions
                ):
                    self.triggered_actions.add("long_press_threshold")
                    if self.long_press_ready_callback:
                        try:
                            if self.long_press_ready_callback():
                                self.triggered_actions.add("long_press_consumed")
                        except Exception:
                            pass

                # Check for Factory Reset (15s) - triggers immediately while holding
                if (
                    duration >= self.factory_reset_duration
                    and "factory_reset" not in self.triggered_actions
                    and "long_press_consumed" not in self.triggered_actions
                ):
                    if self.factory_reset_callback:
                        self.triggered_actions.add("factory_reset")
                        try:
                            self.factory_reset_callback()
                        except Exception:
                            pass

    def _is_physically_released(self) -> bool:
        """Return True when the GPIO line currently reads as released/high."""
        if not self.event_handle:
            return False

        try:
            return self.event_handle.read_value() == 1
        except Exception:
            return False

    def _handle_press(self, current_time: float):
        """Record the start of a new press."""
        self.is_pressed = True
        self.press_start_time = current_time
        self.triggered_actions = set()
        self._release_candidate_since = None

    def _release_is_stable(self, current_time: float) -> bool:
        """Return True only after the button has been continuously released for a short window."""
        if not self._is_physically_released():
            self._release_candidate_since = None
            return False

        if self._release_candidate_since is None:
            self._release_candidate_since = current_time
            return False

        return (current_time - self._release_candidate_since) >= self.release_debounce_seconds

    def _handle_release(self, current_time: float):
        """Handle a release event, including long-press and short-press callbacks."""
        if not self.is_pressed:
            return

        hold_duration = None
        if self.press_start_time:
            hold_duration = current_time - self.press_start_time

        if (
            hold_duration is not None
            and hold_duration >= self.long_press_duration
            and hold_duration < self.factory_reset_duration
            and "factory_reset" not in self.triggered_actions
            and "long_press_consumed" not in self.triggered_actions
            and self.long_press_callback
        ):
            try:
                self.long_press_callback()
                self.last_callback_time = current_time
            except Exception:
                pass
        elif not self.triggered_actions and self.callback:
            try:
                self.callback()
                self.last_callback_time = current_time
            except Exception:
                pass

        self.is_pressed = False
        self.press_start_time = None
        self.triggered_actions = set()
        self._release_candidate_since = None

    def drain_pending_events(self, max_events: int = 32):
        """Discard queued GPIO edge events after a mode transition."""
        if not self.event_handle:
            return 0

        fd = getattr(self.event_handle, "fd", None)
        if fd is None:
            return 0

        drained = 0
        while drained < max_events:
            try:
                ready, _, _ = select.select([fd], [], [], 0)
            except Exception:
                break
            if not ready:
                break

            event_id = self.event_handle.read_event()
            if event_id is None:
                break
            drained += 1

        try:
            if self.event_handle.read_value() == 0:
                self.is_pressed = True
                self.press_start_time = time.time()
            else:
                self.is_pressed = False
                self.press_start_time = None
        except Exception:
            self.is_pressed = False
            self.press_start_time = None

        self.triggered_actions = set()
        self._release_candidate_since = None
        return drained

    def _monitor_loop(self):
        """Monitor for button press/release events."""
        # last_event_time = 0 # REMOVED: debounce tracking
        # debounce_ms = 50  # REMOVED: 50ms debounce - minimal but effective

        while self.monitoring and self.event_handle:
            try:
                fd = self.event_handle.fd
                if fd is None:
                    time.sleep(0.01)
                    continue
                
                # Check if data is available (non-blocking with short timeout)
                ready, _, _ = select.select([fd], [], [], 0.01)
                
                if not ready:
                    # No event available, continue loop
                    continue
                
                # Read all available events in a batch to avoid missing any
                # Process up to 10 events per iteration to handle rapid presses
                events_processed = 0
                max_events_per_iteration = 10
                
                while events_processed < max_events_per_iteration:
                    # Check if more data is available
                    ready, _, _ = select.select([fd], [], [], 0)
                    if not ready:
                        break
                    
                    # Read the event
                    event_id = self.event_handle.read_event()
                    if event_id is None:
                        break
                    
                    events_processed += 1
                    current_time = time.time()

                    # Debounce - REMOVED
                    # time_since_last_event = current_time - last_event_time
                    # if time_since_last_event < (debounce_ms / 1000.0):
                    #    continue
                    # last_event_time = current_time

                    if event_id == GPIOEVENT_EVENT_FALLING_EDGE:
                        if self.event_handle.read_value() == 0 and not self.is_pressed:
                            self._handle_press(current_time)

                    elif event_id == GPIOEVENT_EVENT_RISING_EDGE:
                        if self.is_pressed and self._release_is_stable(current_time):
                            self._handle_release(current_time)
                            # self.last_release_time = current_time  # Track release time for cooldown

            except OSError:
                # File descriptor closed or invalid, wait a bit and continue
                if self.monitoring:
                    time.sleep(0.5)
            except Exception:
                # Other errors - log and continue
                if self.monitoring:
                    time.sleep(0.01)

    def set_callback(self, callback: Callable[[], None]):
        """Register a function to be called on short press."""
        self.callback = callback

    def set_long_press_callback(self, callback: Callable[[], None]):
        """Register a function to be called on long press (3-15 seconds)."""
        self.long_press_callback = callback

    def set_long_press_ready_callback(self, callback: Callable[[], None]):
        """Register a function called once when long-press threshold is reached."""
        self.long_press_ready_callback = callback

    def set_factory_reset_callback(self, callback: Callable[[], None]):
        """Register a function to be called on factory reset press (15+ seconds)."""
        self.factory_reset_callback = callback

    def cleanup(self):
        self.monitoring = False

        if self.monitor_thread:
            self.monitor_thread.join(timeout=1)

        if self.hold_check_thread:
            self.hold_check_thread.join(timeout=1)

        if self.event_handle:
            try:
                self.event_handle.close()
            except Exception:
                pass
            self.event_handle = None

        if self.chip:
            try:
                self.chip.close()
            except Exception:
                pass
            self.chip = None
