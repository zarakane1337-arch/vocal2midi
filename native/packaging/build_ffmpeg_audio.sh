#!/usr/bin/env bash
# Build only the separately executable FFmpeg audio decoder, from a verified
# official upstream release source. Run in MSYS2 UCRT64. No fetching or installing.
set -euo pipefail
if [[ $# -ne 2 ]]; then
  echo "usage: $0 absolute-ffmpeg-source-dir new-absolute-build-dir" >&2; exit 2
fi
src="$1"; build="$2"
[[ -x "$src/configure" || -f "$src/configure" ]] || { echo "Missing source configure" >&2; exit 2; }
[[ ! -e "$build" ]] || { echo "Build destination already exists" >&2; exit 2; }
# The Qt desktop launches a distinct ffmpeg.exe through QProcess; no FFmpeg
# static or shared libraries are linked into VOCAL2MIDI itself.
export PATH="/ucrt64/bin:/usr/bin:/c/Windows/System32"
mkdir -p "$build"
cd "$build"
bash "$src/configure" \
  --target-os=mingw32 --arch=x86_64 --cc=gcc --cxx=g++ \
  --disable-autodetect --disable-network --disable-gpl --disable-nonfree \
  --disable-version3 --disable-doc --disable-debug --disable-x86asm \
  --disable-shared --enable-static --disable-programs --enable-ffmpeg \
  --disable-everything --disable-avdevice --disable-swscale \
  --enable-avcodec --enable-avformat --enable-avfilter --enable-swresample \
  --enable-protocol=file \
  --enable-demuxer=wav,mp3,flac,mov,aac,ogg,asf,matroska \
  --enable-decoder=pcm_u8,pcm_s8,pcm_s16le,pcm_s16be,pcm_s24le,pcm_s24be,pcm_s32le,pcm_s32be,pcm_f32le,pcm_f32be,pcm_f64le,pcm_f64be,pcm_alaw,pcm_mulaw,aac,aac_fixed,aac_latm,mp3,mp3float,mp2,mp2float,flac,vorbis,opus,alac,wmav1,wmav2,wmavoice,wmapro,wmalossless,ac3,eac3 \
  --enable-parser=aac,aac_latm,mpegaudio,flac,vorbis,opus,ac3 \
  --enable-encoder=pcm_s16le --enable-muxer=wav \
  --enable-filter=aresample,aformat,anull,atrim,asetpts,abuffer,abuffersink \
  --pkg-config=false --extra-ldflags=-static \
  2>&1 | tee configure.log
make -j8 2>&1 | tee build.log
test -f ffmpeg.exe
./ffmpeg.exe -L > license.txt 2>&1
./ffmpeg.exe -buildconf > buildconf.txt 2>&1
./ffmpeg.exe -demuxers > demuxers.txt 2>&1
./ffmpeg.exe -decoders > decoders.txt 2>&1
./ffmpeg.exe -encoders > encoders.txt 2>&1
./ffmpeg.exe -filters > filters.txt 2>&1
./ffmpeg.exe -protocols > protocols.txt 2>&1
