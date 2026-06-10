"""
AudioProcessor - پردازش صوتی برای پیدا کردن کورس و ساختن mashup
"""

import logging
import numpy as np
from pathlib import Path

logger = logging.getLogger(__name__)

# ── تنظیمات قابل تغییر ────────────────────────────────────────────────────
PRE_CHORUS_SEC   = 4.0   # چند ثانیه قبل از کورس شروع کنیم
CHORUS_DUR_SEC   = 30.0  # حداکثر مدت هر قطعه (ثانیه)
CROSSFADE_SEC    = 2.0   # مدت crossfade بین قطعه‌ها
TARGET_SR        = 44100 # نرخ نمونه خروجی
TARGET_LUFS      = -14.0 # نرمالایز صدا (LUFS)
# ──────────────────────────────────────────────────────────────────────────


class AudioProcessor:

    def create_mashup(self, track_paths: list[str], output_path: str) -> dict:
        """
        ورودی: لیست مسیر فایل‌های صوتی
        خروجی: dict با کلیدهای success, error, segments
        """
        try:
            import librosa
            import soundfile as sf
        except ImportError as e:
            return {"success": False, "error": f"کتابخانه نصب نیست: {e}"}

        segments = []
        audio_chunks = []

        for path in track_paths:
            try:
                chunk, seg_info = self._extract_chorus_segment(path)
                segments.append(seg_info)
                audio_chunks.append(chunk)
                logger.info(f"✓ {Path(path).name}: chorus @ {seg_info['start']:.1f}s")
            except Exception as e:
                logger.warning(f"✗ {Path(path).name}: {e}")
                # اگر کورس پیدا نشد، از ابتدای آهنگ استفاده می‌کنیم
                try:
                    y, sr = librosa.load(path, sr=TARGET_SR, mono=True)
                    dur = min(CHORUS_DUR_SEC, len(y) / sr)
                    chunk = y[:int(dur * sr)]
                    audio_chunks.append(chunk)
                    segments.append({"start": 0, "end": dur, "method": "fallback"})
                except Exception as e2:
                    return {"success": False, "error": f"خطا در بارگذاری {Path(path).name}: {e2}"}

        if not audio_chunks:
            return {"success": False, "error": "هیچ قطعه‌ای پردازش نشد"}

        # نرمالایز صدای هر قطعه
        audio_chunks = [self._normalize_loudness(c) for c in audio_chunks]

        # اتصال با crossfade
        mashup = self._concat_with_crossfade(audio_chunks, TARGET_SR, CROSSFADE_SEC)

        # ذخیره خروجی
        import soundfile as sf
        sf.write(output_path, mashup, TARGET_SR, format="MP3", subtype="MPEG_LAYER_III")

        return {"success": True, "segments": segments}

    # ── تشخیص کورس ─────────────────────────────────────────────────────────

    def _extract_chorus_segment(self, path: str) -> tuple[np.ndarray, dict]:
        """
        کورس رو پیدا می‌کنه و یه قطعه از PRE_CHORUS_SEC قبلش تا آخر کورس برمی‌گردونه.
        روش: RMS energy + spectral flux + repetition (lag-based autocorrelation)
        """
        import librosa

        y, sr = librosa.load(path, sr=TARGET_SR, mono=True)
        duration = len(y) / sr

        chorus_time = self._detect_chorus_time(y, sr, duration)

        start = max(0.0, chorus_time - PRE_CHORUS_SEC)
        end = min(duration, chorus_time + CHORUS_DUR_SEC)

        start_sample = int(start * sr)
        end_sample = int(end * sr)
        chunk = y[start_sample:end_sample]

        return chunk, {"start": start, "end": end, "chorus_at": chorus_time, "method": "auto"}

    def _detect_chorus_time(self, y: np.ndarray, sr: int, duration: float) -> float:
        """
        چند روش رو ترکیب می‌کنه برای پیدا کردن شروع کورس:
        1. RMS energy (کورس معمولاً بلندتره)
        2. Spectral flux (تغییر ناگهانی طیف)
        3. Structural repetition (کورس تکرار می‌شه)
        """
        import librosa

        hop = 512
        frame_sec = hop / sr

        # ── 1. RMS Energy ──────────────────────────────────────────────────
        rms = librosa.feature.rms(y=y, hop_length=hop)[0]
        rms_smooth = np.convolve(rms, np.ones(20) / 20, mode="same")

        # ── 2. Spectral Flux ───────────────────────────────────────────────
        stft = np.abs(librosa.stft(y, hop_length=hop))
        flux = np.sum(np.diff(stft, axis=1) ** 2, axis=0)
        flux = np.pad(flux, (1, 0))  # align with rms

        # نرمالایز
        rms_n = (rms_smooth - rms_smooth.min()) / (rms_smooth.max() - rms_smooth.min() + 1e-8)
        flux_n = (flux - flux.min()) / (flux.max() - flux.min() + 1e-8)

        # ── 3. Self-Similarity (repetition) ────────────────────────────────
        mfcc = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=20, hop_length=hop)
        # downsample برای سرعت
        step = max(1, mfcc.shape[1] // 500)
        mfcc_ds = mfcc[:, ::step]
        # self-similarity matrix
        ssm = np.dot(mfcc_ds.T, mfcc_ds)
        # lag = ~32 frames (تقریباً یه فراز موسیقی)
        lag = min(32, ssm.shape[0] // 4)
        repetition = np.array([ssm[i, max(0, i - lag)] for i in range(ssm.shape[0])])
        # upsample به سایز rms
        rep_up = np.interp(
            np.linspace(0, 1, len(rms_n)),
            np.linspace(0, 1, len(repetition)),
            repetition,
        )
        rep_n = (rep_up - rep_up.min()) / (rep_up.max() - rep_up.min() + 1e-8)

        # ── ترکیب سیگنال‌ها ────────────────────────────────────────────────
        score = 0.4 * rms_n + 0.2 * flux_n + 0.4 * rep_n

        # نادیده گرفتن ۲۰٪ اول و آخر (اغلب intro/outro هستن)
        ignore_start = int(0.20 * len(score))
        ignore_end = int(0.80 * len(score))
        score[:ignore_start] = 0
        score[ignore_end:] = 0

        # پیک اصلی
        best_frame = int(np.argmax(score))
        chorus_time = best_frame * frame_sec

        # اطمینان از اینکه زمان معقوله
        chorus_time = max(PRE_CHORUS_SEC, min(chorus_time, duration * 0.75))

        return chorus_time

    # ── نرمالایز صدا ────────────────────────────────────────────────────────

    def _normalize_loudness(self, y: np.ndarray, target_rms: float = 0.1) -> np.ndarray:
        """RMS normalization ساده"""
        rms = np.sqrt(np.mean(y ** 2))
        if rms < 1e-8:
            return y
        return y * (target_rms / rms)

    # ── اتصال با crossfade ──────────────────────────────────────────────────

    def _concat_with_crossfade(
        self, chunks: list[np.ndarray], sr: int, fade_sec: float
    ) -> np.ndarray:
        """قطعه‌ها رو با crossfade به هم وصل می‌کنه"""
        fade_samples = int(fade_sec * sr)
        result = chunks[0].copy()

        for chunk in chunks[1:]:
            if len(result) < fade_samples or len(chunk) < fade_samples:
                result = np.concatenate([result, chunk])
                continue

            fade_out = np.linspace(1.0, 0.0, fade_samples)
            fade_in = np.linspace(0.0, 1.0, fade_samples)

            # overlap: آخر result + اول chunk
            result[-fade_samples:] = (
                result[-fade_samples:] * fade_out + chunk[:fade_samples] * fade_in
            )
            result = np.concatenate([result, chunk[fade_samples:]])

        return result
