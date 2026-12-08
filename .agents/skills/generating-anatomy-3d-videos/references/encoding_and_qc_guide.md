# BT.709 H.264 Encoding & Fail-Closed QA Reference

## 1. Preventing Saturated Red Drift (BT.601 vs. BT.709)
FFmpeg converts sRGB PNG sequences to YUV using legacy BT.601 by default and leaves stream tags unset, shifting saturated anatomical reds (`#DC2626`) by 17–19 RGB points in web browsers.
- **Always** run both explicit matrix conversion (`scale=in_range=full:out_color_matrix=bt709:out_range=tv`) and all four stream tags (`-colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv`) via `scripts/encode_bt709.sh`.
- Never add `-colorspace bt709` without converting the underlying pixel matrix.

## 2. Universal Playback & Sharp Labels (`yuv420p` vs. 4K)
- Default universal delivery uses `-c:v libx264 -preset slow -crf 18 -pix_fmt yuv420p -movflags +faststart` so outputs play natively on Safari, QuickTime, iOS, Android, and desktop browsers.
- Use high-contrast white/dark callout pills (`scripts/layout_labels.py`) or render at **4K (`--resolution 4k`) in `yuv420p`** to avoid 4:2:0 chroma blur on thin colored lines.
- Reserve `--master-444` (`yuv444p`) strictly for internal grading intermediates.

## 3. Fail-Closed QA Contract (`scripts/qc_media.py`)
`qc_media.py` rejects any clip that fails:
- `codec_name == "h264"` and `pix_fmt == "yuv420p"`
- `color_space`, `color_primaries`, `color_transfer == "bt709"` and `color_range == "tv"`
- Target aspect ratio and video-stream duration window (checks video stream duration rather than padded AAC container duration)
- Black-frame ratio <= 8% (`blackdetect`) and audio silence ratio <= 12% (`silencedetect` when audio is present)
