#!/usr/bin/env python3
"""
Button wiring test for the chess clock. Press each button in turn: the script
says which one it saw and ticks it off. Ctrl-C to quit.

Before running, stop the clock so it isn't holding the pins:
    sudo systemctl stop chess-clock
Afterwards, start it again:
    sudo systemctl start chess-clock

The shutdown button (GPIO3) is handled by the OS, so it isn't tested here.
Once setup.sh has enabled it, pressing it will halt the Pi, which IS the test.
"""
import sys
import time

from gpiozero import Button

BUTTONS = {
    "Board 1 White": 17, "Board 1 Black": 27,
    "Board 2 White": 22, "Board 2 Black": 23,
    "Board 3 White": 24, "Board 3 Black": 25,
    "Board 4 White": 5,  "Board 4 Black": 6,
    "Pause / reset": 16,
}


def setup():
    seen = set()
    buttons = []

    def make(name, pin):
        b = Button(pin, pull_up=True, bounce_time=0.025)

        def pressed():
            seen.add(name)
            print(f"PRESSED   {name:<14} GPIO{pin:<3} [{len(seen)}/{len(BUTTONS)} seen]")
            if len(seen) == len(BUTTONS):
                print("\nAll nine buttons work. Wiring looks good.\n")

        b.when_pressed = pressed
        b.when_released = lambda: print(f"released  {name}")
        return b

    for name, pin in BUTTONS.items():
        buttons.append(make(name, pin))
    return buttons, seen


def main():
    buttons, seen = setup()
    time.sleep(0.2)
    stuck = [n for (n, _), b in zip(BUTTONS.items(), buttons) if b.is_pressed]
    if stuck:
        print("WARNING: these read as pressed before you touched anything")
        print("(shorted to ground, or a wire on the wrong pin):")
        for n in stuck:
            print("   ", n)
        print()
    print("Press each button. Ctrl-C to quit.\n")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        missing = [n for n in BUTTONS if n not in seen]
        print("\nNever pressed:", ", ".join(missing) if missing else "none, all good")
        sys.exit(0)


if __name__ == "__main__":
    main()
