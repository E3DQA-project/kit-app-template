"""Pilot practice and explicitly configured formal blocks. Each submitted item is an independent JSON record."""
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

OPTIONS = (1, 2, 3, 4, 5)

ANCHORS = {
    "zh-TW": ("非常差", "差", "普通", "好", "非常好"),
    "en": ("Bad", "Poor", "Fair", "Good", "Excellent"),
}


def rating_labels(language, video):
    labels = {n: f"{n}  {anchor}" for n, anchor in zip(OPTIONS, ANCHORS[language])}
    if video:
        # None is an explicit response. A missing key is unanswered.
        labels[None] = "無法判定" if language == "zh-TW" else "Unable to judge"
    return labels


def save_rating(session, language, index, item, replays, scores, *, formal_root=None,
                participant_code=None, trajectory=None):
    if set(scores) != set("EFC") or not all(
        (type(v) is int and v in OPTIONS) or (item[0] == "video" and v is None)
        for v in scores.values()
    ):
        raise ValueError("Incomplete or invalid practice response")
    practice = Path(os.environ.get("PILOT_RATING_DIR", str(Path.home() / ".local/share/e3dqa/pilot-practice")))
    formal = formal_root is not None
    if formal:
        root = Path(formal_root)
        if not root.is_absolute() or root.resolve() == practice.resolve():
            raise ValueError("Choose a separate absolute formal output directory")
        if not participant_code or not participant_code.strip():
            raise ValueError("Missing participant code")
        if item[0] == "interactive":
            if not trajectory or not trajectory.get("samples"):
                raise ValueError("Missing interactive trajectory")
        elif trajectory is not None:
            raise ValueError("Video items cannot have a trajectory")
    else:
        if trajectory is not None or participant_code is not None:
            raise ValueError("Unexpected formal data in practice")
        root = practice
    folder = root / session
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / f"{index:03}.json"
    record = dict(session_id=session, language=language, item=index, mode=item[0], asset=item[1],
                  phase="practice", questionnaire="efc-v3-rehearsal-4", scale="demo-1-5-step-1",
                  unable_to_judge=[key for key in "EFC" if scores[key] is None],
                  replays=replays, scores=scores, saved_at=datetime.now(timezone.utc).isoformat())
    if formal:
        record.update(phase="formal", participant_code=participant_code,
                      questionnaire="efc-pilot-formal-1", scale="acr-1-5-step-1")
        if trajectory is not None:
            record["trajectory"] = trajectory
    with tempfile.NamedTemporaryFile(dir=folder, mode="w", delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(record, f, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if formal:
                # Atomic publish with no overwrite, including retries after an ambiguous NAS error.
                try:
                    os.link(tmp, path)
                except FileExistsError:
                    existing = json.loads(path.read_text())
                    existing.pop("saved_at", None)
                    record.pop("saved_at")
                    if existing != record:
                        raise
            else:
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    return path
