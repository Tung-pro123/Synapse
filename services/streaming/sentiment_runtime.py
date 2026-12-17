"""Unified runtime Vietnamese ABSA analyzer combining ViSoBERT v2, clause evidence & LLM routing."""

from __future__ import annotations

from collections import Counter
import os
from pathlib import Path
import re
import threading
import time
from typing import Any
import json
from hashlib import sha256
from tempfile import NamedTemporaryFile

from services.ai_engine.feedback import film_review_sentiment
from services.ai_engine.llm_client import RotatingLLMClient
from services.ai_engine.text_utils import strip_accents

from .sentiment_absa import (
    ASPECT_CLASSES,
    ASPECTS,
    FILM_ASPECTS,
    INTENTS,
    POLARITIES,
    _build_model_and_dataset_classes,
    collect_raw_logits,
    _predictions_from_raw_logits,
)
from .sentiment_pilot import canonical
from .sentiment_router import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OLLAMA_URL,
    DEFAULT_TEACHER_MODEL,
    RouteLLMClassifier,
    query_teacher_llm,
    should_route_to_teacher,
)

DEFAULT_MODEL_DIR = Path("tmp/sentiment-models/visobert-absa-v2")
DEFAULT_ROUTER_PATH = Path("tmp/sentiment-models/routellm-v2.json")
DEFAULT_MANIFEST_PATH = Path("tmp/sentiment-models/active_manifest.json")

_CLAUSE_SPLIT_RE = re.compile(r"(?:[,;.!?\n]+|\b(?:nhưng|mà|dù|tuy|còn|but)\b)", re.IGNORECASE)
_QUESTION_RE = re.compile(
    r"(?:\?\s*$|\b(?:co\s+.+\s*(?:khong|ko|k|hong|chu|nhi|vay)|hay\s+khong|hay\s+ko|nao\s+co|"
    r"bao\s+nhieu|gia\s+sao|ten\s+gi|the\s+loai\s+gi|goi\s+nao|goi\s+gi|goi\s+y|de\s+xuat|tu\s+van|"
    r"duoc\s+khong|duoc\s+ko|phai\s+khong|phai\s+ko|ha\s+ad|ha\s+mn|ha\s+ban|that\s+ko|that\s+khong)\b)",
    re.IGNORECASE,
)
_SCHEDULE_RE = re.compile(
    r"\b(?:tap\s*(?:moi|sau|tiep|\d+)\s*(?:khi\s+nao|bao\s+gio|may\s+gio|thu\s+may|chieu|ra|mo|co\s+lich)|"
    r"lich\s*(?:chieu|phat)|bao\s+gio\s+co\s+phan|khi\s+nao\s+(?:ra|chieu|mo)|may\s+gio\s+chieu)\b",
    re.IGNORECASE,
)
_PLAYBACK_NEG_RE = re.compile(
    r"\b(?:v502|e103|e403|lag+|giat|dung\s+hinh|dung\s+cung|vang|xoay\s+(?:vong|tit|mai)|"
    r"khung|be\s+hat|vo\s+net|mat\s+tieng|lech\s+(?:tieng|phu\s+de|sub)|treo|den\s+man\s+hinh|"
    r"re\s+re|loi\s+phat|khong\s+(?:mo|phat|tai)\s+duoc|mo\s+khong\s+duoc|chua\s+thay\s+nut\s+phat)\b",
    re.IGNORECASE,
)
_PLAYBACK_POS_RE = re.compile(
    r"\b(?:het\s+(?:loi\s+v502|giat|khung|lag|dung\s+hinh)|app\s+(?:chay\s+)?(?:(?:rat|cuc|sieu|qua|kha)\s+)?(?:muot|on|em|nhanh|xin|on\s+dinh)|"
    r"trinh\s+phat\s+(?:(?:rat|cuc|sieu|qua|kha)\s+)?(?:muot|on|nhanh|em)|ung\s+dung\s+(?:(?:rat|cuc|sieu|qua|kha)\s+)?(?:muot|on|nhanh)|phat\s+ngon|xem\s+duoc\s+.+\s*roi|"
    r"khop\s+(?:khau\s+hinh|tieng|phu\s+de)|tai\s+nhanh|load\s+vu\s+vu)\b",
    re.IGNORECASE,
)
_SARCASM_PREFIX_RE = re.compile(r"\b(?:hay\s+ghe|tuyet\s+voi|tuyet\s+cu\s+meo|dinh\s+cao|xuat\s+sac)\b", re.IGNORECASE)
_NEGATION_PREFIX_RE = re.compile(r"\b(?:khong\s+the\s+khen|chang\s+the\s+khen|khong\s+me\s+noi|noi\s+(?:ca\s+)?da\s+ga\s+vi\s+(?:qua\s+do|choi))\b", re.IGNORECASE)
_AMBIGUOUS_RE = re.compile(
    r"^(?:(?:vay\s+)?(?:con\s+)?(?:cai\s+(?:do|kia|nay)|cho\s+do|tap\s+do|ban\s+kia|the\s+a|nhu\s+vay)|cái\s+đó)"
    r"\s*(?:thi\s+)?(?:sao|the\s+nao|on(?:\s+(?:chua|ko|khong))?)\s*(?:nhi|a|vay)?[?!.\s]*$",
    re.IGNORECASE,
)

_ASPECT_LEXICON = {
    "music": ("nhac", "am nhac", "giai dieu", "ost", "soundtrack", "bai hat", "ban phoi"),
    "plot": ("cot truyen", "kich ban", "noi dung", "mach truyen", "tinh tiet", "doan ket", "cai ket", "plot twist", "nut that"),
    "acting": ("dien vien", "dien xuat", "nam chinh", "nu chinh", "nam phu", "nu phu", "thoai", "vai dien", "dong dat"),
    "director": ("dao dien", "dan dung", "dung phim", "cu may", "goc may", "xu ly canh"),
    "visual": ("hinh anh", "khung hinh", "mau phim", "anh sang", "ky xao", "hieu ung", "quay phim", "bo cuc"),
    "playback": ("app", "ung dung", "trinh phat", "web", "v502", "e103", "e403", "lag", "giat", "vang", "dung hinh", "xoay", "tieng", "phu de", "load"),
}

_POS_CUES_ACCENTED = (
    "hay quá", "hay lắm", "hay thật", "hay thiệt", "hay ghê", "cuốn", "đỉnh", "xuất sắc", "tuyệt",
    "mượt", "đẹp", "khéo", "tinh tế", "sâu sắc", "bõ công", "đáng xem", "đáng coi", "5 sao",
    "mê ly", "mãn nhãn", "diễn đạt", "đóng đạt", "hấp dẫn", "lôi cuốn", "chất lượng", "hài lòng",
    "thích", "ngoạn mục", "nghe lại mấy lần", "phát ngon", "ổn áp",
)
_NEG_CUES_ACCENTED = (
    "dở", "chán", "tệ", "nhạt", "rối", "gượng", "sượng", "hụt hẫng", "vụng", "rối mắt",
    "lê thê", "nhàm", "buồn ngủ", "khó chịu", "phát bực", "phí tiền", "thất vọng",
    "giật", "lag", "văng", "treo", "đứng hình", "chói tai", "rè rè", "tối đen", "bể hạt", "cứng đơ",
)
_POS_CUES_PLAIN = (
    "hay qua", "hay lam", "hay that", "hay vcl", "cuon", "xuat sac", "muot", "5 sao",
    "dang xem", "man nhan", "hap dan", "loi cuon", "phat ngon",
)
_NEG_CUES_PLAIN = (
    "phim do", "do qua", "do that", "do te", "chan that", "chan om", "te hai", "that vong",
    "hut hang", "cung do", "le the", "buon ngu", "kho chiu", "phat buc", "laggg", "giat lag",
)
_NEU_CUES = ("tam duoc", "tam on", "binh thuong", "tron vai", "trung binh", "tron tria", "vua van")


_RUNTIME_LOCK = threading.Lock()
_LOAD_LOCK = threading.Lock()
_CACHED_BUNDLE: dict[str, Any] = {}


def _split_clauses_with_spans(text: str) -> list[tuple[int, int, str]]:
    """Split text on punctuation/conjunctions while preserving exact Unicode code-point offsets."""
    spans: list[tuple[int, int, str]] = []
    pos = 0
    for match in _CLAUSE_SPLIT_RE.finditer(text):
        seg_start, seg_end = pos, match.start()
        raw_seg = text[seg_start:seg_end]
        left_trim = len(raw_seg) - len(raw_seg.lstrip())
        right_trim = len(raw_seg) - len(raw_seg.rstrip())
        s = seg_start + left_trim
        e = seg_end - right_trim
        if s < e and text[s:e].strip():
            spans.append((s, e, text[s:e]))
        pos = match.end()
    if pos < len(text):
        raw_seg = text[pos:]
        left_trim = len(raw_seg) - len(raw_seg.lstrip())
        right_trim = len(raw_seg) - len(raw_seg.rstrip())
        s = pos + left_trim
        e = len(text) - right_trim
        if s < e and text[s:e].strip():
            spans.append((s, e, text[s:e]))
    if not spans and text.strip():
        stripped = text.strip()
        idx = text.find(stripped)
        spans.append((idx, idx + len(stripped), stripped))
    return spans


def _detect_clause_aspect(clause_plain: str) -> str:
    for aspect, keywords in _ASPECT_LEXICON.items():
        if any(re.search(rf"\b{re.escape(kw)}\b", clause_plain) for kw in keywords):
            return aspect
    return "overall"


def deterministic_absa(text: str, *, parent_text: str = "") -> dict[str, Any]:
    """Fast clause-aware ABSA fallback used when PyTorch/checkpoint is disabled or unavailable."""
    raw_text = str(text or "")
    plain_full = strip_accents(raw_text).casefold().strip()
    if not raw_text.strip():
        return {"status": "uncertain", "intents": [], "opinions": []}

    if _AMBIGUOUS_RE.match(plain_full) and not str(parent_text or "").strip():
        return {"status": "uncertain", "intents": [], "opinions": []}

    clauses = _split_clauses_with_spans(raw_text)
    opinions: list[dict[str, Any]] = []
    intents: set[str] = set()
    used_aspects: set[str] = set()

    has_pb_issue_anywhere = bool(_PLAYBACK_NEG_RE.search(plain_full))

    for s, e, snippet in clauses:
        cl_plain = " " + strip_accents(snippet).casefold() + " "
        is_sched = bool(_SCHEDULE_RE.search(cl_plain))
        is_q = is_sched or "?" in snippet or bool(_QUESTION_RE.search(cl_plain))

        if is_sched:
            intents.add("schedule_question")
        elif is_q:
            intents.add("question")

        # Playback errors/praise first so app feedback never pollutes film praise
        if _PLAYBACK_NEG_RE.search(cl_plain):
            if "playback" not in used_aspects:
                opinions.append({"aspect": "playback", "sentiment": "negative", "start": s, "end": e, "evidence": snippet, "confidence": 0.88})
                used_aspects.add("playback")
            continue
        if _PLAYBACK_POS_RE.search(cl_plain):
            if "playback" not in used_aspects:
                opinions.append({"aspect": "playback", "sentiment": "positive", "start": s, "end": e, "evidence": snippet, "confidence": 0.88})
                used_aspects.add("playback")
            continue

        # Sarcasm guard ("Hay ghê" paired with playback complaint in same comment)
        if _SARCASM_PREFIX_RE.search(cl_plain) and has_pb_issue_anywhere:
            continue

        # Pure question/recommendation asks shouldn't emit positive opinions
        if is_q and not re.search(r"\b(?:nhung|tuy|du)\b", cl_plain):
            continue

        # Negated praise / inverted idioms
        aspect = _detect_clause_aspect(cl_plain)
        if _NEGATION_PREFIX_RE.search(cl_plain):
            if aspect not in used_aspects:
                opinions.append({"aspect": aspect, "sentiment": "negative", "start": s, "end": e, "evidence": snippet, "confidence": 0.85})
                used_aspects.add(aspect)
            continue

        # Standard sentiment cues (accented exact cues first to avoid "đó" vs "dở" collisions)
        cl_acc = " " + snippet.casefold() + " "
        sentiment: str | None = None
        if any(re.search(rf"\b{re.escape(w)}\b", cl_plain) for w in _NEU_CUES):
            sentiment = "neutral"
        elif any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", cl_acc) for w in _NEG_CUES_ACCENTED) or any(
            re.search(rf"\b{re.escape(w)}\b", cl_plain) for w in _NEG_CUES_PLAIN
        ):
            sentiment = "negative"
        elif any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", cl_acc) for w in _POS_CUES_ACCENTED) or any(
            re.search(rf"\b{re.escape(w)}\b", cl_plain) for w in _POS_CUES_PLAIN
        ):
            sentiment = "positive"
        else:
            fallback_sent = film_review_sentiment(snippet, has_film=True)
            if fallback_sent in POLARITIES:
                sentiment = fallback_sent

        if sentiment in POLARITIES:
            if aspect == "overall" and parent_text:
                p_plain = strip_accents(parent_text).casefold()
                if any(kw in p_plain for kw in _ASPECT_LEXICON["playback"]):
                    aspect = "playback"
            if aspect not in used_aspects:
                opinions.append({"aspect": aspect, "sentiment": sentiment, "start": s, "end": e, "evidence": snippet, "confidence": 0.84})
                used_aspects.add(aspect)

    if opinions:
        intents.add("opinion")
    if not intents:
        if _SCHEDULE_RE.search(plain_full):
            intents.add("schedule_question")
        elif "?" in raw_text or _QUESTION_RE.search(plain_full):
            intents.add("question")
        else:
            intents.add("other")

    if "schedule_question" in intents and "question" in intents:
        intents.discard("question")
    if "other" in intents and len(intents) > 1:
        intents.discard("other")

    # Save confidences before canonical strips extra fields
    conf_by_key = {(o["aspect"], o["sentiment"], o["start"], o["end"]): o["confidence"] for o in opinions}
    canon = canonical({"status": "labeled", "intents": sorted(intents), "opinions": opinions}, raw_text)
    enriched_ops = [
        {**op, "confidence": conf_by_key.get((op["aspect"], op["sentiment"], op["start"], op["end"]), 0.85)}
        for op in canon["opinions"]
    ]
    return {"status": canon["status"], "intents": canon["intents"], "opinions": enriched_ops}


def _resolve_manifest_path(manifest_path: Path | None = None) -> Path:
    env_manifest = os.getenv("SYNAPSE_ABSA_MANIFEST_PATH", "").strip()
    if manifest_path is not None:
        return Path(manifest_path)
    if env_manifest:
        return Path(env_manifest)
    return DEFAULT_MANIFEST_PATH


def _read_active_manifest(manifest_path: Path | None = None) -> dict[str, Any] | None:
    path = _resolve_manifest_path(manifest_path)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except Exception:
        return None


def _resolve_bundle_slot_and_paths(
    model_dir: Path | None = None,
    router_path: Path | None = None,
    device: str | None = None,
    manifest_path: Path | None = None,
    *,
    read_manifest: bool = True,
) -> tuple[str, Path, Path, str, str | None]:
    env_model = os.getenv("SYNAPSE_ABSA_MODEL_DIR", "").strip()
    env_router = os.getenv("SYNAPSE_ABSA_ROUTER_PATH", "").strip()
    req_dev = (device or os.getenv("SYNAPSE_ABSA_DEVICE") or "auto").strip().lower()
    m_path = _resolve_manifest_path(manifest_path)

    manifest = _read_active_manifest(m_path) if (read_manifest and model_dir is None and not env_model) else None
    run_id = str(manifest.get("run_id") or "") if manifest else None

    if model_dir is not None:
        resolved_model_dir = Path(model_dir)
    elif env_model:
        resolved_model_dir = Path(env_model)
    elif manifest and manifest.get("model_dir"):
        resolved_model_dir = Path(str(manifest["model_dir"]))
    else:
        resolved_model_dir = DEFAULT_MODEL_DIR

    if router_path is not None:
        resolved_router_path = Path(router_path)
    elif manifest and manifest.get("router_path"):
        resolved_router_path = Path(str(manifest["router_path"]))
    elif env_router:
        resolved_router_path = Path(env_router)
    else:
        resolved_router_path = DEFAULT_ROUTER_PATH

    if model_dir is None and not env_model:
        slot_key = f"active|{m_path.resolve()}|{router_path or env_router}|{req_dev}"
    else:
        slot_key = f"{resolved_model_dir.resolve()}|{resolved_router_path.resolve()}|{req_dev}"
    return slot_key, resolved_model_dir, resolved_router_path, req_dev, (run_id or None)


def _build_bundle_from_disk(
    resolved_model_dir: Path,
    resolved_router_path: Path,
    req_dev: str,
    *,
    run_id: str | None = None,
    warmup: bool = False,
) -> dict[str, Any]:
    ckpt_file = resolved_model_dir / "best_model.pt"
    tok_dir = resolved_model_dir / "tokenizer"
    if not (ckpt_file.is_file() and tok_dir.is_dir()):
        raise FileNotFoundError(f"Missing checkpoint or tokenizer in {resolved_model_dir}")

    torch, _, _, _, AutoTokenizer, _, _, Cls = _build_model_and_dataset_classes()
    if req_dev == "auto":
        dev = "cuda" if torch.cuda.is_available() else "cpu"
    else:
        dev = req_dev

    ckpt = torch.load(ckpt_file, map_location=dev, weights_only=True)
    if not isinstance(ckpt, dict) or "model_state_dict" not in ckpt or "backbone" not in ckpt:
        raise ValueError(f"Invalid ABSA checkpoint payload in {ckpt_file}")

    tok = AutoTokenizer.from_pretrained(tok_dir)
    from_cfg = bool(ckpt.get("from_config_only", False))
    version = ckpt.get("architecture_version", 2)
    if version not in (2, 3):
        raise ValueError(f"Unsupported ABSA architecture {version}")
    model = Cls(backbone=ckpt["backbone"], from_config_only=from_cfg, irony_head=version == 3).to(dev)
    model.load_state_dict(ckpt["model_state_dict"])
    model.eval()

    router = None
    router_meta: dict[str, Any] = {}
    if resolved_router_path.is_file():
        router_meta = json.loads(resolved_router_path.read_text(encoding="utf-8"))
        if "classifier" in router_meta:
            router = RouteLLMClassifier.from_dict(router_meta["classifier"])

    version_prefix = str(ckpt.get("model_version_prefix") or (f"visobert-absa-{run_id}" if run_id else "visobert-absa-v2"))
    bundle = {
        "model": model,
        "tokenizer": tok,
        "device": dev,
        "logit_bias": ckpt.get("logit_bias"),
        "temperature": float(ckpt.get("temperature") or 1.0),
        "model_version": f"{version_prefix}-ep{ckpt.get('epoch', '?')}",
        "model_dir": str(resolved_model_dir),
        "router_path": str(resolved_router_path),
        "run_id": run_id,
        "router": router,
        "router_meta": router_meta,
        "irony_head": version == 3,
    }
    if warmup:
        warm_row = [{"id": "warmup:0", "source": "runtime", "text": "Phim hay quá", "parent_text": ""}]
        collect_raw_logits(model, tok, warm_row, batch_size=1, device=dev)
    return bundle


def _load_runtime_bundle(
    model_dir: Path | None = None,
    router_path: Path | None = None,
    device: str | None = None,
    manifest_path: Path | None = None,
) -> dict[str, Any] | None:
    """Lazy-load cached ViSoBERT checkpoint and optional RouteLLM classifier (O(1) hot path)."""
    if os.getenv("SYNAPSE_ABSA_ENABLED", "1").strip() == "0":
        return None
    path_args = {"model_dir": model_dir, "router_path": router_path, "device": device, "manifest_path": manifest_path}
    slot_key, *_ = _resolve_bundle_slot_and_paths(**path_args, read_manifest=False)
    with _RUNTIME_LOCK:
        cached = _CACHED_BUNDLE.get(slot_key)
        if cached is not None:
            return cached

    with _LOAD_LOCK:
        slot_key, resolved_model_dir, resolved_router_path, req_dev, run_id = _resolve_bundle_slot_and_paths(**path_args)
        with _RUNTIME_LOCK:
            cached = _CACHED_BUNDLE.get(slot_key)
            if cached is not None:
                return cached
        ckpt_file = resolved_model_dir / "best_model.pt"
        tok_dir = resolved_model_dir / "tokenizer"
        if not (ckpt_file.is_file() and tok_dir.is_dir()):
            return None
        try:
            bundle = _build_bundle_from_disk(
                resolved_model_dir,
                resolved_router_path,
                req_dev,
                run_id=run_id,
                warmup=False,
            )
        except (RuntimeError, FileNotFoundError, ValueError, OSError):
            return None
        with _RUNTIME_LOCK:
            _CACHED_BUNDLE[slot_key] = bundle
        return bundle


def reload_runtime_bundle(
    *,
    model_dir: Path | None = None,
    router_path: Path | None = None,
    device: str | None = None,
    manifest_path: Path | None = None,
    warmup: bool = True,
) -> dict[str, Any]:
    """Warm-preload candidate bundle off-lock, run warmup forward pass, then atomically swap pointer."""
    slot_key, resolved_model_dir, resolved_router_path, req_dev, run_id = _resolve_bundle_slot_and_paths(
        model_dir=model_dir,
        router_path=router_path,
        device=device,
        manifest_path=manifest_path,
    )
    with _LOAD_LOCK:
        # Build and warm up completely outside _RUNTIME_LOCK so live readers never stall.
        # Any exception leaves existing _CACHED_BUNDLE untouched.
        new_bundle = _build_bundle_from_disk(
            resolved_model_dir,
            resolved_router_path,
            req_dev,
            run_id=run_id,
            warmup=warmup,
        )
        with _RUNTIME_LOCK:
            previous = _CACHED_BUNDLE.get(slot_key)
            _CACHED_BUNDLE[slot_key] = new_bundle
        return {
            "reloaded": True,
            "slot_key": slot_key,
            "previous_model_version": previous.get("model_version") if isinstance(previous, dict) else None,
            "model_version": new_bundle["model_version"],
            "model_dir": new_bundle["model_dir"],
            "router_path": new_bundle["router_path"],
            "run_id": new_bundle.get("run_id"),
            "device": new_bundle["device"],
        }


def candidate_artifact_hashes(directory: Path) -> dict[str, str]:
    required = {"visobert/best_model.pt", "routellm.json"}
    tokenizer_files = [
        path for path in (directory / "visobert" / "tokenizer").rglob("*") if path.is_file()
    ]
    if not tokenizer_files:
        raise ValueError("Candidate tokenizer is missing")
    paths = sorted([*(directory / item for item in required), *tokenizer_files])
    fingerprints = {}
    for path in paths:
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError("Candidate artifact points outside candidate directory")
        fingerprint = sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                fingerprint.update(chunk)
        fingerprints[path.relative_to(directory).as_posix()] = fingerprint.hexdigest()
    return fingerprints


def activate_prepared_candidate(run_id: str) -> dict[str, Any]:
    """Warm a prepared bundle and persist its pointer before publishing it in memory."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", run_id):
        raise ValueError("Invalid candidate run ID")
    if os.getenv("SYNAPSE_ABSA_MODEL_DIR", "").strip():
        raise ValueError("Explicit model override prevents candidate activation")

    manifest_path = _resolve_manifest_path()
    root = (manifest_path.parent / "candidates").resolve()
    directory = (root / run_id).resolve()
    if directory.parent != root:
        raise ValueError("Invalid candidate directory")
    prepared = json.loads((directory / "prepared.json").read_text(encoding="utf-8"))
    model_dir, router_path = directory / "visobert", directory / "routellm.json"
    if prepared["run_id"] != run_id or prepared["gate"].get("passed") is not True:
        raise ValueError("Candidate has not passed evaluation")
    if prepared["model_dir"] != str(model_dir) or prepared["router_path"] != str(router_path):
        raise ValueError("Candidate artifacts do not match the prepared paths")

    slot_key, _, _, device, _ = _resolve_bundle_slot_and_paths(manifest_path=manifest_path)
    with _LOAD_LOCK:
        if candidate_artifact_hashes(directory) != prepared["artifacts"]:
            raise ValueError("Candidate artifacts changed after preparation")
        router = json.loads(router_path.read_text(encoding="utf-8"))
        if Path(router.get("backbone_model_dir", "")).resolve() != model_dir:
            raise ValueError("Candidate model and router do not match")
        current = _read_active_manifest(manifest_path) or {}
        if current.get("run_id") not in {prepared.get("previous_run_id"), run_id}:
            raise ValueError("Active model changed after candidate preparation")
        with _RUNTIME_LOCK:
            cached = _CACHED_BUNDLE.get(slot_key)
            if current.get("run_id") == run_id and cached and cached.get("run_id") == run_id:
                return {"reloaded": True, "run_id": run_id, "model_dir": str(model_dir), "router_path": str(router_path)}
        new_bundle = _build_bundle_from_disk(model_dir, router_path, device, run_id=run_id, warmup=True)
        # Keep inference on the old in-memory bundle until the disk pointer is durable.
        if current.get("run_id") != run_id:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=manifest_path.parent, delete=False) as file:
                staged_manifest = Path(file.name)
                try:
                    json.dump(prepared, file, ensure_ascii=False)
                    file.flush()
                    os.fsync(file.fileno())
                except BaseException:
                    file.close()
                    staged_manifest.unlink(missing_ok=True)
                    raise
            try:
                staged_manifest.replace(manifest_path)
            finally:
                staged_manifest.unlink(missing_ok=True)
        with _RUNTIME_LOCK:
            _CACHED_BUNDLE[slot_key] = new_bundle
    return {"reloaded": True, "run_id": run_id, "model_dir": str(model_dir), "router_path": str(router_path)}


_SOFT_BREAK = re.compile(r"(?<=\bnha)\s+|(?<=\bnhé)\s+|(?<=\bghê)\s+|(?<=\bđấy)\s+", re.I)
_CLAUSE_POLARITY_MIN = 0.55  # provisional guard, independent of whole-comment confidence


def _select_clause_evidence_with_model(
    text: str,
    active_opinions: list[tuple[str, str, float]],
    bundle: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Reuse clause predictions for evidence and opposite opinions on the same aspect."""
    if not active_opinions:
        return [], []
    clauses = []
    for start, end, snippet in _split_clauses_with_spans(text):
        # Keep dependent negation in context ("xem hết mà không buồn ngủ").
        if clauses and text[clauses[-1][1]:start].strip().casefold() == "mà" and re.match(
            r"(?:không|chẳng|chả|ko)\b", snippet, re.I
        ):
            start = clauses.pop()[0]
        # Chat often omits punctuation after a sentence-final particle.
        for boundary in _SOFT_BREAK.finditer(text, start, end):
            if len(text[boundary.end():end].split()) >= 3:
                clauses.append((start, boundary.start(), text[start:boundary.start()]))
                start = boundary.end()
        clauses.append((start, end, text[start:end]))
    if len(clauses) == 1:
        s, e, snip = clauses[0]
        return [
            {"aspect": asp, "sentiment": sent, "confidence": round(conf, 4), "start": s, "end": e, "evidence": snip}
            for asp, sent, conf in active_opinions
        ], []

    clause_rows = [
        {"id": f"cl:{i}", "source": "runtime", "text": snip, "parent_text": ""}
        for i, (_, _, snip) in enumerate(clauses)
    ]
    raw_a, raw_i, raw_u, _ = collect_raw_logits(
        bundle["model"], bundle["tokenizer"], clause_rows, batch_size=max(8, len(clause_rows)), device=bundle["device"]
    )
    cl_preds = _predictions_from_raw_logits(
        clause_rows, raw_a, raw_i, raw_u, logit_bias=bundle.get("logit_bias"), temperature=bundle.get("temperature", 1.0)
    )

    out: list[dict[str, Any]] = []
    conflicts = []
    for asp, sent, full_conf in active_opinions:
        polarities = {
            polarity
            for pred in cl_preds
            for polarity in ("positive", "negative")
            if pred["aspects"][asp]["probs"].get(polarity, 0) >= _CLAUSE_POLARITY_MIN
        }
        if len(polarities) == 2:
            conflicts.append(asp)
        best_idx = 0
        best_score = -1.0
        lex_kws = _ASPECT_LEXICON.get(asp, ())
        for idx, ((_, _, snip), cl_pred) in enumerate(zip(clauses, cl_preds)):
            p_sent = float(cl_pred["aspects"][asp]["probs"].get(sent, 0.0))
            lex_bonus = 0.08 if any(kw in strip_accents(snip).casefold() for kw in lex_kws) else 0.0
            score = p_sent + lex_bonus
            if score > best_score:
                best_score = score
                best_idx = idx
        s, e, snip = clauses[best_idx]
        out.append({
            "aspect": asp,
            "sentiment": sent,
            "confidence": round(full_conf, 4),
            "start": s,
            "end": e,
            "evidence": snip,
        })
    return out, conflicts


def summarize_absa_metrics(
    status: str,
    intents: list[str],
    opinions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute exact product counters & backward-compatible comment sentiment from ABSA outputs."""
    has_film_praise = status == "labeled" and any(
        op.get("aspect") in FILM_ASPECTS and op.get("sentiment") == "positive" for op in opinions
    )
    has_overall_praise = status == "labeled" and any(
        op.get("aspect") == "overall" and op.get("sentiment") == "positive" for op in opinions
    )
    has_playback_issue = status == "labeled" and any(
        op.get("aspect") == "playback" and op.get("sentiment") == "negative" for op in opinions
    )
    film_pos = sum(1 for op in opinions if op.get("aspect") in FILM_ASPECTS and op.get("sentiment") == "positive")
    film_neg = sum(1 for op in opinions if op.get("aspect") in FILM_ASPECTS and op.get("sentiment") == "negative")
    pb_pos = sum(1 for op in opinions if op.get("aspect") == "playback" and op.get("sentiment") == "positive")
    pb_neg = sum(1 for op in opinions if op.get("aspect") == "playback" and op.get("sentiment") == "negative")

    if status != "labeled" or not opinions:
        compat_sentiment = "neutral"
    elif film_pos > 0 and film_neg == 0:
        compat_sentiment = "positive"
    elif film_neg > 0 and film_pos == 0:
        compat_sentiment = "negative"
    elif film_pos > 0 and film_neg > 0:
        compat_sentiment = "mixed"
    elif pb_neg > 0 and pb_pos == 0:
        compat_sentiment = "negative"
    elif pb_pos > 0 and pb_neg == 0:
        compat_sentiment = "positive"
    else:
        compat_sentiment = "neutral"

    return {
        "has_film_praise": bool(has_film_praise),
        "has_overall_praise": bool(has_overall_praise),
        "has_playback_issue": bool(has_playback_issue),
        "film_positive_aspects": film_pos,
        "film_negative_aspects": film_neg,
        "compat_sentiment": compat_sentiment,
    }


def _extract_raw_head(local_pred: dict[str, Any]) -> dict[str, Any]:
    """Build compact immutable local ViSoBERT head snapshot for DB persistence & RouteLLM."""
    return {
        "aspects": local_pred["aspects"],
        "intents": list(local_pred.get("intents") or []),
        "intent_probs": dict(local_pred.get("intent_probs") or {}),
        "uncertain": bool(local_pred.get("uncertain")),
        "uncertain_prob": float(local_pred.get("uncertain_prob", 0.0)),
        "min_film_aspect_confidence": float(local_pred.get("min_film_aspect_confidence", 0.0)),
    }


def _materialize_local_output(
    raw_text: str,
    local_pred: dict[str, Any],
    bundle: dict[str, Any],
) -> dict[str, Any]:
    """Post-process local ViSoBERT head outputs into canonical intents, verbatim spans & raw_head."""
    raw_head = _extract_raw_head(local_pred)
    if local_pred.get("uncertain"):
        status = "uncertain"
        intents_out: list[str] = []
        opinions_out: list[dict[str, Any]] = []
    else:
        status = "labeled"
        active = [
            (asp, local_pred["aspects"][asp]["label"], float(local_pred["aspects"][asp]["confidence"]))
            for asp in ASPECTS
            if local_pred["aspects"][asp]["label"] in POLARITIES
        ]
        opinions_raw, conflicts = _select_clause_evidence_with_model(raw_text, active, bundle)
        if conflicts:
            return {
                "model_version": bundle["model_version"], "status": "uncertain",
                "intents": [], "opinions": [], "confidence": 0.0,
                "raw_head": {**raw_head, "clause_conflicts": conflicts},
            }
        conf_by_span = {(o["aspect"], o["sentiment"], o["start"], o["end"]): o["confidence"] for o in opinions_raw}
        intents_in = list(local_pred.get("intents") or [])
        if "schedule_question" in intents_in and "question" in intents_in:
            intents_in = [i for i in intents_in if i != "question"]
        if opinions_raw and "opinion" not in intents_in:
            intents_in.append("opinion")
        if not opinions_raw and "opinion" in intents_in:
            intents_in = [i for i in intents_in if i != "opinion"]
        if "other" in intents_in and len(set(intents_in)) > 1:
            intents_in = [i for i in intents_in if i != "other"]
        if not intents_in:
            intents_in = ["other"]
        canon = canonical({"status": "labeled", "intents": intents_in, "opinions": opinions_raw}, raw_text)
        intents_out = canon["intents"]
        opinions_out = [
            {**op, "confidence": conf_by_span.get((op["aspect"], op["sentiment"], op["start"], op["end"]), 0.85)}
            for op in canon["opinions"]
        ]
    return {
        "model_version": bundle["model_version"],
        "status": status,
        "intents": intents_out,
        "opinions": opinions_out,
        "confidence": float(local_pred.get("min_film_aspect_confidence", 0.0)),
        "raw_head": raw_head,
    }


def _predictions_disagree(
    local_raw_head: dict[str, Any],
    teacher_status: str,
    teacher_intents: list[str],
    teacher_opinions: list[dict[str, Any]],
) -> bool:
    """Return True when Teacher prediction differs from Local top-1 status, aspect-polarity set, or intents."""
    local_status = "uncertain" if bool(local_raw_head.get("uncertain")) else "labeled"
    if local_status != teacher_status:
        return True
    if teacher_status == "uncertain":
        return False
    local_ops = {
        (asp, str(local_raw_head["aspects"][asp]["label"]))
        for asp in ASPECTS
        if str(local_raw_head["aspects"][asp]["label"]) in POLARITIES
    }
    teacher_ops = {
        (str(op.get("aspect")), str(op.get("sentiment")))
        for op in teacher_opinions
        if op.get("aspect") in ASPECTS and op.get("sentiment") in POLARITIES
    }
    if local_ops != teacher_ops:
        return True
    local_intents = {str(x) for x in (local_raw_head.get("intents") or [])}
    teacher_intent_set = {str(x) for x in teacher_intents}
    return local_intents != teacher_intent_set


def analyze_comment_absa(
    text: str,
    *,
    parent_text: str = "",
    comment_id: str = "runtime:0",
    source: str = "runtime",
    model_dir: Path | None = None,
    router_path: Path | None = None,
    device: str | None = None,
    manifest_path: Path | None = None,
    allow_llm: bool | None = None,
    routing_mode: str | None = None,
    selective_tau: float | None = None,
    routellm_threshold: float | None = None,
    ollama_url: str | None = None,
    teacher_provider: str | None = None,
    teacher_model: str | None = None,
    llm_client: RotatingLLMClient | None = None,
) -> dict[str, Any]:
    """Run unified local ViSoBERT v2 -> Selective/RouteLLM -> Gemini/Ollama Teacher analysis with verbatim evidence."""
    t0 = time.perf_counter()
    raw_text = str(text or "")
    row = {"id": comment_id, "source": source, "text": raw_text, "parent_text": str(parent_text or "")}

    use_llm = (
        allow_llm
        if allow_llm is not None
        else (os.getenv("SYNAPSE_ABSA_TEACHER_ENABLED", "0").strip() == "1")
    )
    mode = (routing_mode or os.getenv("SYNAPSE_ABSA_ROUTING_MODE", "auto")).strip().lower()
    bundle = _load_runtime_bundle(
        model_dir=model_dir,
        router_path=router_path,
        device=device,
        manifest_path=manifest_path,
    )

    if bundle is None:
        fb = deterministic_absa(raw_text, parent_text=parent_text)
        summary = summarize_absa_metrics(fb["status"], fb["intents"], fb["opinions"])
        return {
            "schema_version": "absa_v2",
            "model_version": "deterministic_absa_v2",
            "routing": "fallback_deterministic",
            "router_score": None,
            "status": fb["status"],
            "intents": fb["intents"],
            "opinions": fb["opinions"],
            "confidence": round(
                min((o["confidence"] for o in fb["opinions"]), default=0.85),
                4,
            ),
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "local_prediction": None,
            "teacher_prediction": None,
            "disagreement": False,
            **summary,
        }

    options = {"include_irony": True} if bundle.get("irony_head") else {}
    logits = collect_raw_logits(bundle["model"], bundle["tokenizer"], [row], batch_size=1,
                                device=bundle["device"], **options)
    raw_a, raw_i, raw_u = logits[:3]
    local_pred = _predictions_from_raw_logits(
        [row], raw_a, raw_i, raw_u, logit_bias=bundle.get("logit_bias"), temperature=bundle.get("temperature", 1.0)
    )[0]
    local_raw_head = _extract_raw_head(local_pred)
    if options:
        local_raw_head["irony_probability"] = round(float(logits[4][0].sigmoid()), 6)

    router: RouteLLMClassifier | None = bundle.get("router")
    router_meta = bundle.get("router_meta") or {}
    default_tau = float(
        os.getenv("SYNAPSE_ABSA_SELECTIVE_TAU") or router_meta.get("selective_default_tau") or 0.72
    )
    default_prob = float(router_meta.get("routellm_default_prob") or 0.55)
    tau = selective_tau if selective_tau is not None else default_tau
    r_thresh = routellm_threshold if routellm_threshold is not None else default_prob

    router_score = router.score_batch([row], [local_pred])[0] if router is not None else None
    effective_mode = mode
    threshold = r_thresh if mode == "routellm" else tau
    if effective_mode == "auto":
        if router_meta.get("calibration_ready"):
            effective_mode = router_meta["selected_mode"]
            threshold = float(router_meta["selected_threshold"])
        elif router_meta.get("recommendation") == "use_selective_threshold" or router is None:
            effective_mode = "selective"
            threshold = tau
        else:
            effective_mode = "routellm"
            threshold = r_thresh
    if effective_mode == "routellm" and router_score is None:
        effective_mode, threshold = "selective", tau
    should_escalate = should_route_to_teacher(
        local_pred, mode=effective_mode, threshold=threshold, router_score=router_score, enabled=bool(use_llm)
    )
    from .irony_policy import irony_requires_review

    irony_tau = os.getenv("SYNAPSE_ABSA_IRONY_ROUTE_THRESHOLD")
    try:
        irony_risk = irony_requires_review(local_raw_head.get("irony_probability"),
                                          float(irony_tau) if irony_tau else None)
    except ValueError:
        irony_risk = False
    if irony_risk and use_llm and effective_mode != "off":
        should_escalate = True
    mat = None
    if not should_escalate:
        mat = _materialize_local_output(raw_text, local_pred, bundle)
        local_raw_head.update(mat["raw_head"])
        if local_raw_head.get("clause_conflicts") and use_llm and effective_mode != "off":
            should_escalate = True
    routing_label = "local_visobert"
    if should_escalate:
        routing_label = "escalated_routellm" if effective_mode == "routellm" else "escalated_selective"

    if should_escalate:
        resolved_teacher_provider = (
            teacher_provider
            or os.getenv("SYNAPSE_ABSA_TEACHER_PROVIDER")
            or router_meta.get("teacher_provider")
            or "auto"
        )
        resolved_teacher_model = (
            teacher_model
            or os.getenv("SYNAPSE_ABSA_TEACHER_MODEL")
            or router_meta.get("teacher_model")
            or None
        )
        t_res = query_teacher_llm(
            row,
            provider=resolved_teacher_provider,
            model=resolved_teacher_model,
            base_url=ollama_url or os.getenv("OLLAMA_BASE_URL", DEFAULT_OLLAMA_URL),
            timeout=25,
            llm_client=llm_client,
        )
        if t_res.get("valid"):
            status = "uncertain" if t_res.get("uncertain") else "labeled"
            intents = [] if status == "uncertain" else list(t_res.get("intents") or ["other"])
            opinions = list(t_res.get("opinions") or [])
            used_teacher_model = str(t_res.get("model") or resolved_teacher_model or DEFAULT_GEMINI_MODEL)
            teacher_snapshot = {
                "provider": str(t_res.get("provider") or resolved_teacher_provider),
                "model": used_teacher_model,
                "status": status,
                "intents": intents,
                "opinions": opinions,
            }
            disagreement = _predictions_disagree(local_raw_head, status, intents, opinions)
            summary = summarize_absa_metrics(status, intents, opinions)
            return {
                "schema_version": "absa_v2",
                "model_version": f"{bundle['model_version']}+{used_teacher_model}",
                "routing": routing_label,
                "router_score": round(float(router_score), 4) if router_score is not None else None,
                "status": status,
                "intents": intents,
                "opinions": opinions,
                "confidence": 0.9,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "local_prediction": local_raw_head,
                "teacher_prediction": teacher_snapshot,
                "disagreement": disagreement,
                **summary,
            }
        routing_label = "local_after_llm_fallback"

    if mat is None:
        mat = _materialize_local_output(raw_text, local_pred, bundle)
    if irony_risk and effective_mode != "off":
        mat = dict(mat, status="uncertain", intents=[], opinions=[], confidence=0.0)
    summary = summarize_absa_metrics(mat["status"], mat["intents"], mat["opinions"])
    return {
        "schema_version": "absa_v2",
        "model_version": mat["model_version"],
        "routing": routing_label,
        "router_score": round(float(router_score), 4) if router_score is not None else None,
        "status": mat["status"],
        "intents": mat["intents"],
        "opinions": mat["opinions"],
        "confidence": mat["confidence"],
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "local_prediction": {**mat["raw_head"], **local_raw_head},
        "teacher_prediction": None,
        "disagreement": False,
        **summary,
    }


def aggregate_absa_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate public analyzed comments into film praise, playback issues & 7-aspect counters."""
    total_public = 0
    film_praise_comments = 0
    overall_praise_comments = 0
    playback_issue_comments = 0
    uncertain_comments = 0
    pending_comments = 0
    failed_comments = 0
    aspect_counts: dict[str, dict[str, int]] = {
        asp: {"positive": 0, "negative": 0, "neutral": 0} for asp in ASPECTS
    }
    intent_counts: Counter[str] = Counter()
    evidence_samples: list[dict[str, Any]] = []

    for row in rows:
        status = row.get("status") or "labeled"
        if status == "pending":
            pending_comments += 1
            continue
        if status == "failed":
            failed_comments += 1
            continue
        if status not in {"labeled", "uncertain"}:
            continue
        total_public += 1
        if status == "uncertain":
            uncertain_comments += 1
            continue
        opinions = row.get("opinions")
        if isinstance(opinions, str):
            opinions = json.loads(opinions or "[]")
        intents = row.get("intents")
        if isinstance(intents, str):
            intents = json.loads(intents or "[]")

        for it in set(intents or []):
            intent_counts[str(it)] += 1
        seen_film_praise = False
        seen_overall_praise = False
        seen_playback_neg = False
        counted_aspects = set()
        for op in opinions or []:
            asp = op.get("aspect")
            sent = op.get("sentiment")
            if asp in aspect_counts and sent in POLARITIES and (asp, sent) not in counted_aspects:
                aspect_counts[asp][sent] += 1
                counted_aspects.add((asp, sent))
            if asp in FILM_ASPECTS and sent == "positive":
                seen_film_praise = True
            if asp == "overall" and sent == "positive":
                seen_overall_praise = True
            if asp == "playback" and sent == "negative":
                seen_playback_neg = True
            if len(evidence_samples) < 12 and op.get("evidence"):
                evidence_samples.append({
                    "message_id": row.get("message_id"),
                    "film_id": row.get("film_id") or "",
                    "aspect": asp,
                    "sentiment": sent,
                    "evidence": op.get("evidence"),
                })
        film_praise_comments += int(bool(row.get("has_film_praise", seen_film_praise)))
        overall_praise_comments += int(bool(row.get("has_overall_praise", seen_overall_praise)))
        playback_issue_comments += int(bool(row.get("has_playback_issue", seen_playback_neg)))

    return {
        "denominator_public_comments": total_public,
        "processed_comments": total_public,
        "pending_comments": pending_comments,
        "failed_comments": failed_comments,
        "film_praise_comments": film_praise_comments,
        "overall_praise_comments": overall_praise_comments,
        "playback_issue_comments": playback_issue_comments,
        "uncertain_comments": uncertain_comments,
        "aspect_counts": aspect_counts,
        "intent_counts": dict(intent_counts),
        "evidence_highlights": evidence_samples,
    }
