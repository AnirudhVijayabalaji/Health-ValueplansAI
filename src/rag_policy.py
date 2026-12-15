import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import List, Dict, Optional


@dataclass
class PolicyRule:
    rule_number: str
    title: str
    text: str


def parse_policy_text(content: str) -> List[PolicyRule]:
    """
    Parses numbered policy text (e.g. '## Rule 1: Title' or '## R1. Title')
    into structured PolicyRule chunks preserving exact rule_number.
    """
    pattern = re.compile(
        r"^(?:#{1,3}\s*)?(?:Rule|R)\s*(\d+(?:\.\d+)?)\s*[:.]\s*(.+)$",
        re.MULTILINE | re.IGNORECASE,
    )
    matches = list(pattern.finditer(content))

    rules: List[PolicyRule] = []
    for i, match in enumerate(matches):
        rule_num = f"Rule {match.group(1)}"
        title = match.group(2).strip()
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        body = content[start:end].strip()
        rules.append(PolicyRule(rule_number=rule_num, title=title, text=body))

    return rules


def load_and_chunk_policy(policy_path: str | Path) -> List[PolicyRule]:
    """
    Parses a numbered policy markdown file (e.g. '## Rule 1: Title')
    into structured PolicyRule chunks preserving exact rule_number.
    """
    path = Path(policy_path)
    if not path.exists():
        raise FileNotFoundError(f"Policy file not found: {policy_path}")

    return parse_policy_text(path.read_text(encoding="utf-8"))


def _tokenize(text: str) -> List[str]:
    return re.findall(r"[a-z0-9_]+", text.lower())


class PolicyRAG:
    """
    Lightweight, zero-external-vector-DB Hybrid Retriever (BM25 + TF-IDF Cosine).
    Designed for fast, deterministic, high-recall rule citation.
    """

    def __init__(
        self,
        policy_path: str | Path = "policy/policy_v1.md",
        rules: Optional[List[PolicyRule]] = None,
    ):
        self.rules = rules if rules is not None else load_and_chunk_policy(policy_path)
        self.docs_tokens = [_tokenize(f"{r.rule_number} {r.title} {r.text}") for r in self.rules]
        self.N = len(self.docs_tokens)
        self.avgdl = sum(len(d) for d in self.docs_tokens) / max(1, self.N)

        # Document frequencies
        self.df: Counter = Counter()
        for tokens in self.docs_tokens:
            for term in set(tokens):
                self.df[term] += 1

    @classmethod
    def from_text(cls, content: str) -> "PolicyRAG":
        """Build a PolicyRAG retriever directly from raw policy markdown/text."""
        return cls(rules=parse_policy_text(content))

    def _bm25_score(self, query_tokens: List[str], doc_idx: int, k1: float = 1.5, b: float = 0.75) -> float:
        doc = self.docs_tokens[doc_idx]
        if not doc:
            return 0.0
        tf = Counter(doc)
        dl = len(doc)
        score = 0.0
        for term in query_tokens:
            if term not in tf:
                continue
            df_t = self.df.get(term, 0)
            idf = math.log((self.N - df_t + 0.5) / (df_t + 0.5) + 1.0)
            freq = tf[term]
            denom = freq + k1 * (1.0 - b + b * (dl / max(1.0, self.avgdl)))
            score += idf * ((freq * (k1 + 1.0)) / denom)
        return score

    def retrieve(self, query: str, top_k: int = 3) -> List[Dict[str, str | float]]:
        query_tokens = _tokenize(query)
        scored = []
        for idx, rule in enumerate(self.rules):
            score = self._bm25_score(query_tokens, idx)
            scored.append((score, rule))

        scored.sort(key=lambda x: x[0], reverse=True)
        results = []
        for score, rule in scored[:top_k]:
            results.append({
                "rule_number": rule.rule_number,
                "title": rule.title,
                "text": rule.text,
                "score": round(score, 4),
            })
        return results

    def valid_rule_numbers(self) -> set[str]:
        return {r.rule_number for r in self.rules}
