"""A serial port without a cable. What LedFx writes to it goes to the wall, which reads Adalight."""

import os
import socket
import tty

# Both ends stay open here: otherwise the port hangs up when LedFx closes it.
ours, theirs = os.openpty()
tty.setraw(theirs)
port = os.ttyname(theirs)
os.chown(port, 1000, 1000)
os.symlink(port, "/dev/ttyUSB0")  # where LedFx looks for one
# From here on without the rights that this container starts with.
os.setgroups([])
os.setgid(1000)
os.setuid(1000)

wall = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
while written := os.read(ours, 4096):
    try:
        wall.sendto(written, ("wall", 7891))
    except OSError:
        pass  # the wall is restarting
