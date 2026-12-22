#!/bin/sh
# Test music, generated so that it is nobody's: a beat of 120 a minute, 8 seconds loud and 8 quiet.
# Its cover is red on the left and blue on the right.
set -eu
# One without a cover is from before it had one.
ffprobe -loglevel error -select_streams v -show_entries stream=index -of csv=p=0 \
	/music/steady-beat.flac 2>/dev/null | grep -q . && exit
beat='0.8*sin(2*PI*60*t)*exp(-12*mod(t,0.5))'
hat='0.15*sin(2*PI*8000*t)*exp(-30*mod(t+0.25,0.5))'
tune='0.2*sin(2*PI*(440+110*floor(mod(t,4)))*t)'
# Under another name first, so that a run that was stopped leaves no half of it.
ffmpeg -loglevel error -f lavfi -i 'color=red:s=150x300[l];color=blue:s=150x300[r];[l][r]hstack' \
	-frames:v 1 -y /tmp/cover.png
ffmpeg -loglevel error -f lavfi \
	-i "aevalsrc='($beat+$hat+$tune)*if(lt(mod(t,16),8),0.9,0.1)':s=48000:d=160,aformat=channel_layouts=stereo" \
	-i /tmp/cover.png -map 0 -map 1 -c:v copy -disposition:v attached_pic \
	-metadata title='Steady Beat' -metadata artist='Test Bed' -metadata album='Generated' \
	-metadata track=1 -sample_fmt s16 -y /music/unfinished.flac
mv /music/unfinished.flac /music/steady-beat.flac
