"""
Vital correlator: check a decoded capture against the VitalRecorder `.vital`
recorded at the same time, which holds the same data already decoded.

  - EEG: lines up each decoded waveform channel with each EEG track of the
    `.vital` (cross-correlation), then fits vital = scale * counts + offset.
    A correlation of 1.000 means the channel is that track, and the scale is
    the conversion to microvolts.
  - Numeric tracks (BIS, SQI, EMG, SR, SEF, TOTPOW...): for every byte offset of
    the other message types and every reading (u8, int16, uint16, int32, uint32,
    float32, little-endian) and scale, counts how often the decoded value equals
    the `.vital` value at the same time, and reports the best field for each track.

Input: a USBPcap capture (.pcapng), or the `_frames.csv` written by
src.protocols.bis_binary (or its prefix) with the
capture `_summary.json` next to it for the absolute start time (usbpcap_conversation
writes `t0`; serial_tap writes `start_time`), and a `.vital` file or a folder of
them (the one that overlaps the capture is used).

Needs numpy and vitaldb (PC only).

Usage:
  python -m src.analysis.vital_correlator dumps/vr_binario3.pcapng recordings
  python -m src.analysis.vital_correlator dumps/vr_binario3 recordings
      [--vital-window 10] [--t0 EPOCH] [--top 1]

With a .pcapng (or a prefix whose .pcapng is newer than its decoded files) it
decodes the capture itself, so there is no stale intermediate file.
"""
import argparse
import csv
import datetime
import glob
import json
import os
import struct
import sys
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

import numpy as np

from src.protocols.bis_binary import Frame, waveform_layout, waveform_samples

READINGS = {"u8": ("<B", 1), "i16": ("<h", 2), "u16": ("<H", 2),
            "i32": ("<i", 4), "u32": ("<I", 4), "f32": ("<f", 4)}
SCALES = (1, 0.1, 0.01, 0.001)
LAGS = (-2, -1, 0, 1, 2)          # frames of the 1 Hz type, to absorb timing differences


# ---------------------------------------------------------------- inputs

def load_frames(path: str) -> List[Frame]:
    with open(path, newline="") as f:
        return [Frame(int(r["offset"]), bytes.fromhex(r["hex"]), float(r["t_rel_s"]) if r["t_rel_s"] else None)
                for r in csv.DictReader(f)]


def frames_from_capture(path: str) -> Tuple[List[Frame], float]:
    """BIS frames straight from a USBPcap capture, with times relative to its start."""
    from src.acquisition.usbpcap_conversation import extract_conversation
    from src.protocols.bis_binary import find_frames
    with open(path, "rb") as f:
        conv = extract_conversation(f.read())
    t0 = conv.summary["t0"]
    stream, times = bytearray(), []
    for m in conv.messages:
        if m.direction == "D2H" and m.data:
            times.append((len(stream), m.ts - t0))
            stream += m.data
    frames, _ = find_frames(bytes(stream), times)
    return frames, t0


def find_newer_capture(prefix: str) -> Optional[str]:
    """The prefix's .pcapng/.pcap if it was saved after the decoded files, which are then stale."""
    frames_path = prefix + "_frames.csv"
    for ext in (".pcapng", ".pcap"):
        pcap = prefix + ext
        if os.path.isfile(pcap) and (not os.path.isfile(frames_path)
                                     or os.path.getmtime(pcap) > os.path.getmtime(frames_path)):
            return pcap
    return None


def capture_t0(summary_path: str) -> Optional[float]:
    if not os.path.isfile(summary_path):
        return None
    with open(summary_path) as f:
        summary = json.load(f)
    if "t0" in summary:
        return float(summary["t0"])
    if "start_time" in summary:
        return datetime.datetime.fromisoformat(summary["start_time"]).timestamp()
    return None


def pick_vital(path: str, start: float, end: float):
    """The .vital that overlaps [start, end] most, the ranges of all readable
    candidates, and the files that could not be read (with the reason).
    A folder is searched with its subfolders."""
    import vitaldb
    if os.path.isdir(path):
        paths = sorted(glob.glob(os.path.join(path, "**", "*.vital"), recursive=True))
    else:
        paths = [path] if os.path.isfile(path) else []
    ranges, errors = [], []
    for p in paths:
        try:
            vf = vitaldb.VitalFile(p, header_only=True)
        except Exception as e:                  # unreadable, or still being written
            errors.append((p, str(e) or type(e).__name__))
            continue
        if not vf.dtstart or not vf.dtend:
            errors.append((p, "no records (still recording, or empty)"))
            continue
        ranges.append((p, vf.dtstart, vf.dtend))
    best, best_overlap = None, 0.0
    for p, a, b in ranges:
        overlap = min(b, end) - max(a, start)
        if overlap > best_overlap:
            best, best_overlap = p, overlap
    return best, ranges, errors


# ---------------------------------------------------------------- EEG

TYPE_WAV, TYPE_NUM = 1, 2        # vitaldb track types (srate is not reliable: numeric tracks may have one)


def best_shift(reference: np.ndarray, signal: np.ndarray, min_overlap: int) -> int:
    """Shift d such that reference[i] lines up with signal[i - d], with the
    strongest correlation over at least `min_overlap` samples. Either series may
    start or end first (the capture can be longer than the recording)."""
    ref = np.nan_to_num(reference - np.nanmean(reference))
    sig = np.nan_to_num(signal - np.nanmean(signal))
    n = 1 << int(np.ceil(np.log2(len(ref) + len(sig))))
    corr = np.fft.irfft(np.fft.rfft(ref, n) * np.conj(np.fft.rfft(sig, n)), n)
    shifts = np.arange(-(len(sig) - min_overlap), len(ref) - min_overlap + 1)
    if len(shifts) == 0:
        return 0
    return int(shifts[np.argmax(np.abs(corr[shifts % n]))])


def fit_channel(reference: np.ndarray, signal: np.ndarray, min_overlap: Optional[int] = None) -> Dict:
    """Line up `signal` with `reference` and fit reference = scale * signal + offset."""
    if min_overlap is None:
        min_overlap = max(10, min(len(reference), len(signal)) // 4)
    d = best_shift(reference, signal, min_overlap)
    i0, i1 = max(0, d), min(len(reference), d + len(signal))
    ref, sig = reference[i0:i1], signal[i0 - d:i1 - d]
    keep = ~np.isnan(ref) & ~np.isnan(sig)
    ref, sig = ref[keep], sig[keep]
    result = {"lag_samples": d, "samples": int(keep.sum()), "r": float("nan"),
              "scale": float("nan"), "offset": float("nan")}
    if len(ref) >= 10 and ref.std() > 0 and sig.std() > 0:
        scale, offset = np.polyfit(sig, ref, 1)
        result.update(r=round(float(np.corrcoef(sig, ref)[0, 1]), 4), scale=float(scale), offset=float(offset))
    return result


def correlate_eeg(frames: List[Frame], vf, t0: float, window_s: float) -> List[Dict]:
    by_type = defaultdict(list)
    for f in frames:
        by_type[f.msg_type].append(f)
    wave_tracks = [n for n in vf.get_track_names() if vf.trks[n].type == TYPE_WAV]
    results = []
    for mtype, group in by_type.items():
        layout = waveform_layout(group[0].data)
        if not layout or any(waveform_layout(f.data) != layout for f in group):
            continue
        channels, rate, _ = layout
        samples = np.array([s for f in group for s in waveform_samples(f.data, channels)], dtype=float)
        start, end = t0 + group[0].t - window_s, t0 + group[-1].t + window_s
        for track in wave_tracks:
            data = vf.to_numpy([track], 1 / rate, return_timestamp=True)
            sel = (data[:, 0] >= start) & (data[:, 0] <= end)
            reference, ref_times = data[sel, 1], data[sel, 0]
            if len(reference) < 10 * rate or np.all(np.isnan(reference)):
                continue
            for ch in range(channels):
                fit = fit_channel(reference, samples[:, ch], min_overlap=int(10 * rate))
                # How far the capture clock is from the recording clock, from the alignment.
                fit["clock_offset_s"] = round(float(ref_times[0] + fit["lag_samples"] / rate
                                                    - (t0 + group[0].t)), 3)
                results.append(dict(fit, type=f"0x{mtype:02x}", channel=ch + 1, track=track))
    return results


# ---------------------------------------------------------------- numeric tracks

def field_values(datas: List[bytes], offset: int, reading: str) -> Optional[np.ndarray]:
    fmt, size = READINGS[reading]
    if any(len(d) < offset + size for d in datas):
        return None
    return np.array([struct.unpack_from(fmt, d, offset)[0] for d in datas], dtype=float)


def vital_at(times: np.ndarray, values: np.ndarray, when: np.ndarray, tolerance: float = 0.6) -> np.ndarray:
    """Value of the nearest record to each time in `when`, NaN if none within tolerance."""
    idx = np.clip(np.searchsorted(times, when), 1, len(times) - 1)
    left, right = times[idx - 1], times[idx]
    nearest = np.where(np.abs(when - left) <= np.abs(right - when), idx - 1, idx)
    out = values[nearest].astype(float)
    out[np.abs(times[nearest] - when) > tolerance] = np.nan
    return out


def correlate_numeric(frames: List[Frame], vf, t0: float, top: int = 1,
                      clock_offset: float = 0.0) -> Dict[str, List[Dict]]:
    by_type = defaultdict(list)
    for f in frames:
        if f.msg_type is not None and not waveform_layout(f.data):
            by_type[f.msg_type].append(f)
    tracks = {}
    for name in vf.get_track_names():
        trk = vf.trks[name]
        if trk.type != TYPE_NUM or not trk.recs or isinstance(trk.recs[0]["val"], str):
            continue
        times = np.array([r["dt"] for r in trk.recs], dtype=float)
        values = np.array([float(np.ravel(r["val"])[0]) for r in trk.recs], dtype=float)
        order = np.argsort(times)
        tracks[name] = (times[order], values[order])

    # Every non-constant reading of every offset, computed once per message type.
    fields = []
    for mtype, group in by_type.items():
        datas = [f.data for f in group]
        when = t0 + clock_offset + np.array([f.t for f in group])
        period = float(np.median(np.diff(when))) if len(when) > 1 else 1.0
        width = min(len(d) for d in datas)
        for offset in range(width):
            for reading in READINGS:
                raw = field_values(datas, offset, reading)
                if raw is not None and np.all(np.isfinite(raw)) and not np.all(raw == raw[0]):
                    fields.append((f"0x{mtype:02x}", offset, reading, raw, when, period))

    found: Dict[str, List[Dict]] = {}
    for name, (times, values) in tracks.items():
        if len(times) < 2:
            continue
        candidates = []
        truths = {}
        for mtype, offset, reading, raw, when, period in fields:
            for lag in LAGS:
                key = (mtype, lag)
                if key not in truths:
                    truths[key] = vital_at(times, values, when + lag * period)
                truth = truths[key]
                keep = ~np.isnan(truth)
                if keep.sum() < 10:
                    continue
                for scale in SCALES:
                    tol = max(0.06, 0.51 * scale)
                    match = float(np.mean(np.abs(raw[keep] * scale - truth[keep]) <= tol))
                    candidates.append({"type": mtype, "offset": offset, "reading": reading, "scale": scale,
                                       "lag": lag, "match": round(match, 3), "n": int(keep.sum())})
        candidates.sort(key=lambda c: (-c["match"], abs(c["lag"]), READINGS[c["reading"]][1], -c["scale"]))
        found[name] = candidates[:top]
    return found


# ---------------------------------------------------------------- report

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Compare a decoded BIS capture with the .vital recorded with it.")
    parser.add_argument("capture", help="prefix of the decoded capture (or its _frames.csv)")
    parser.add_argument("vital", help=".vital file, or a folder of them")
    parser.add_argument("--t0", type=float, help="absolute start of the capture, epoch seconds (default: summary)")
    parser.add_argument("--vital-window", type=float, default=10.0, help="seconds of margin to search the EEG lag")
    parser.add_argument("--top", type=int, default=1, help="candidates to show per numeric track")
    args = parser.parse_args(argv)

    try:
        import vitaldb
    except ImportError:
        print("Error: needs the vitaldb package: py -m pip install vitaldb")
        return 1

    capture = args.capture
    if capture.endswith("_frames.csv"):
        capture = capture[:-len("_frames.csv")]
    pcap = capture if capture.lower().endswith((".pcapng", ".pcap")) else find_newer_capture(capture)
    prefix = os.path.splitext(capture)[0] if pcap == capture else capture

    if pcap:
        if not os.path.isfile(pcap):
            print(f"Error: {pcap} does not exist.")
            return 1
        print(f"Decoding {pcap} directly")
        frames, t0 = frames_from_capture(pcap)
        if args.t0 is not None:
            t0 = args.t0
    else:
        frames_path = prefix + "_frames.csv"
        if not os.path.isfile(frames_path):
            print(f"Error: {frames_path} does not exist. Pass the .pcapng, or run src.protocols.bis_binary first.")
            return 1
        frames = load_frames(frames_path)
        t0 = args.t0 if args.t0 is not None else capture_t0(prefix + "_summary.json")
    if not frames or frames[0].t is None:
        print("Error: no BIS frames with times (decode the _timeline.csv or pass the .pcapng, not a .bin).")
        return 1
    if t0 is None:
        print(f"Error: no start time in {prefix}_summary.json; pass --t0.")
        return 1

    start, end = t0 + frames[0].t, t0 + frames[-1].t
    path, ranges, errors = pick_vital(args.vital, start, end)
    fmt = lambda t: datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")
    print(f"Capture: {fmt(start)} to {fmt(end)}, {len(frames)} frames")
    for p, reason in errors:
        print(f"Could not read {p}: {reason}")
    if not path:
        if not ranges:
            print(f"No readable .vital file in {args.vital} (subfolders included). Copy there the one")
            print("VitalRecorder saved during the capture, after stopping the recording.")
            return 1
        print("No .vital overlaps the capture. Files seen:")
        for p, a, b in ranges:
            print(f"  {os.path.relpath(p, args.vital) if os.path.isdir(args.vital) else p}: "
                  f"{fmt(a)} to {fmt(b)}")
        print("Both times come from this PC's clock (not the monitor's), so these recordings are from")
        print("other moments. Record the .vital in VitalRecorder while Wireshark is capturing.")
        return 1
    print(f"Vital:   {os.path.basename(path)}")
    vf = vitaldb.VitalFile(path)
    names = vf.get_track_names()
    print(f"Tracks:  {', '.join(names)}")

    eeg = correlate_eeg(frames, vf, t0, args.vital_window)
    print("\nEEG (vital = scale * counts + offset):")
    if not eeg:
        print("  no waveform track to compare")
    for e in sorted(eeg, key=lambda e: (e["track"], -abs(np.nan_to_num(e["r"])))):
        print(f"  type {e['type']} ch{e['channel']} vs {e['track']:<16} r {e['r']:+.4f}  "
              f"scale {e['scale']:.6g}  offset {e['offset']:.4g}  "
              f"clock offset {e['clock_offset_s']:+.3f} s ({e['samples']} samples)")

    good = [e["clock_offset_s"] for e in eeg if np.nan_to_num(e["r"]) > 0.9]
    clock_offset = float(np.median(good)) if good else 0.0
    if good:
        print(f"\nClock offset of the recording vs the capture, from the EEG: {clock_offset:+.3f} s")
    numeric = correlate_numeric(frames, vf, t0, args.top, clock_offset)
    print("\nNumeric tracks (best field of the other message types):")
    for name, cands in numeric.items():
        if not cands:
            print(f"  {name:<16} no candidate")
        for c in cands:
            print(f"  {name:<16} type {c['type']} +{c['offset']:<4} {c['reading']:<4} x{c['scale']:<6g} "
                  f"lag {c['lag']:+d}: {c['match']:.0%} of {c['n']} seconds match")

    out = prefix + "_correlation.json"
    with open(out, "w") as f:
        json.dump({"vital": os.path.basename(path), "tracks": names, "eeg": eeg, "clock_offset_s": clock_offset,
                   "numeric": numeric}, f, indent=2)
    print(f"\nWritten: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
