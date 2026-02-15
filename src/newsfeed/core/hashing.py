import hashlib
import re


def sha1_text(s: str) -> str:
    return hashlib.sha1((s or "").encode("utf-8", errors="ignore")).hexdigest()


def normalize_text(s: str) -> str:
    s = s or ""
    s = s.replace("\u00A0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def make_external_id(source_type: str, source_name: str, key_material: str) -> str:
    # Stable id for this exact source item
    base = f"{source_type}|{source_name}|{key_material}"
    return sha1_text(base)


def make_content_hash(text: str, links: str = "") -> str:
    # Cross-source dedupe fingerprint (best-effort)
    base = f"{normalize_text(text)}|{normalize_text(links)}"
    return sha1_text(base)
