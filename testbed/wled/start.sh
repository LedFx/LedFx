#!/bin/sh
# Puts the emulated ESP32 on the network in place of this container: with its address, and with every
# packet, so that broadcast and mDNS work too. Only DHCP stays here, to tell it that address.
set -eu
mac=00:00:00:00:00:03 # the one in an emulated ESP32's fuses
address=$(ip -4 -o addr show eth0 | awk '{ print $4 }')
ip=${address%/*}

ip link set eth0 address "$mac"
ip addr flush dev eth0
ip tuntap add tap0 mode tap
ip link set tap0 up
ip addr add "${ip%.*}.254/${address#*/}" dev tap0
for device in eth0 tap0; do tc qdisc add dev $device ingress; done
all="protocol all prio 2 u32 match u32 0 0 action mirred egress redirect dev"
tc filter add dev tap0 parent ffff: protocol ip prio 1 u32 match ip dport 67 0xffff action pass
tc filter add dev tap0 parent ffff: $all eth0
tc filter add dev eth0 parent ffff: $all tap0
dnsmasq --port=0 --interface=tap0 --dhcp-range="$ip,$ip,infinite"

# LEDs on a pin aren't emulated: the firmware waits for them for ever. It can also send its pixels on
# over DDP, and here they go to the wall. There, a test sees what the firmware made of LedFx's packets.
wall=$(getent ahostsv4 wall | awk '{ print $1; exit }')
mkdir -p /tmp/files
cat > /tmp/files/cfg.json <<-END
	{
		"id": { "mdns": "wled", "name": "Real WLED" },
		"hw": { "led": { "total": 100, "ins": [
			{ "type": 80, "pin": [$(echo "$wall" | tr . ,)], "start": 0, "len": 100, "order": 1 }
		] } },
		"def": { "on": false, "bri": 255 }
	}
END
cp /flash.bin /tmp/flash.bin
# The file system's place and size are in WLED's tools/WLED_ESP32_16MB_9MB_FS.csv.
/mklittlefs --create /tmp/files --page 256 --block 4096 --size $((0x9E0000)) /tmp/files.bin > /dev/null
dd if=/tmp/files.bin of=/tmp/flash.bin bs=4096 seek=$((0x610)) conv=notrunc status=none

exec /opt/qemu/bin/qemu-system-xtensa -nographic -machine esp32 \
	-drive file=/tmp/flash.bin,if=mtd,format=raw \
	-nic tap,model=open_eth,ifname=tap0,script=no,downscript=no \
	-global driver=timer.esp32.timg,property=wdt_disable,value=true
