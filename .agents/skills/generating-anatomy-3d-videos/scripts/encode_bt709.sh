#!/usr/bin/env bash
set -euo pipefail

# Color-accurate BT.709 H.264 MP4 encoder for 3D anatomy PNG sequences.
# Prevents BT.601 saturated red drift and Safari/QuickTime yuv444p incompatibility.

usage() {
  cat <<'EOF'
Usage: encode_bt709.sh --frames-dir DIR --output FILE.mp4 [OPTIONS]

Required:
  --frames-dir DIR      Directory containing frame_0001.png ... sequence
  --output FILE.mp4     Destination MP4 path

Optional:
  --pattern PATTERN     Input filename pattern (default: frame_%04d.png)
  --fps NUM             Input/output frame rate (default: 30)
  --crf NUM             x264 CRF quality (default: 18; visually lossless 8-bit)
  --preset NAME         x264 preset (default: slow)
  --audio FILE          Optional audio/voiceover track to mux (encoded as AAC 192k)
  --master-444          Encode intermediate yuv444p master (NOT for Safari/QuickTime)
  -h, --help            Show this help message
EOF
}

FRAMES_DIR=""
OUTPUT=""
PATTERN="frame_%04d.png"
FPS="30"
CRF="18"
PRESET="slow"
AUDIO=""
MASTER_444="0"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --frames-dir) FRAMES_DIR="$2"; shift 2 ;;
    --output) OUTPUT="$2"; shift 2 ;;
    --pattern) PATTERN="$2"; shift 2 ;;
    --fps) FPS="$2"; shift 2 ;;
    --crf) CRF="$2"; shift 2 ;;
    --preset) PRESET="$2"; shift 2 ;;
    --audio) AUDIO="$2"; shift 2 ;;
    --master-444) MASTER_444="1"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done

if [[ -z "${FRAMES_DIR}" || -z "${OUTPUT}" ]]; then
  echo "ERROR: --frames-dir and --output are required." >&2
  usage >&2
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "ERROR: ffmpeg not found in PATH." >&2
  exit 1
fi

mkdir -p "$(dirname "${OUTPUT}")"

PIX_FMT="yuv420p"
PROFILE_ARGS=(-profile:v high -level:v 4.2)
if [[ "${MASTER_444}" == "1" ]]; then
  PIX_FMT="yuv444p"
  PROFILE_ARGS=(-profile:v high444)
fi

# Explicit BT.709 matrix conversion (out_color_matrix=bt709, limited TV range)
# plus all four stream metadata tags so browsers decode anatomical reds accurately.
VF_CHAIN="scale=in_range=full:out_color_matrix=bt709:out_range=tv,format=${PIX_FMT}"

CMD=(
  ffmpeg -y -hide_banner -loglevel error
  -framerate "${FPS}"
  -i "${FRAMES_DIR}/${PATTERN}"
)

if [[ -n "${AUDIO}" ]]; then
  CMD+=(-i "${AUDIO}")
fi

CMD+=(
  -vf "${VF_CHAIN}"
  -c:v libx264
  -preset "${PRESET}"
  -crf "${CRF}"
  "${PROFILE_ARGS[@]}"
  -pix_fmt "${PIX_FMT}"
  -colorspace bt709
  -color_primaries bt709
  -color_trc bt709
  -color_range tv
  -movflags +faststart
)

if [[ -n "${AUDIO}" ]]; then
  CMD+=(-c:a aac -b:a 192k -shortest)
else
  CMD+=(-an)
fi

CMD+=("${OUTPUT}")

"${CMD[@]}"

printf '{"status":"ok","output":"%s","pix_fmt":"%s","colorspace":"bt709","fps":%s,"crf":%s}\n' \
  "${OUTPUT}" "${PIX_FMT}" "${FPS}" "${CRF}"
