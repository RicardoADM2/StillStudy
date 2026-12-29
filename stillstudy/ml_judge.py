from __future__ import annotations

import base64
import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import joblib
import requests
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from .models import AppConfig, BrowserTelemetry, EvaluationSample, VisionConfig, utc_now_iso
from .sensors import ScreenSample, WebcamSample

# Built-in labeled corpus covering university Physics/Math/CS study vs distractions.
BUILTIN_TRAINING_SAMPLES: list[tuple[str, int]] = [
    # --- STUDY (1) ---
    ("sumatrapdf.exe Tipler Mosca Fisica Vol 1 mechanics kinematics.pdf", 1),
    ("acrobat.exe Tipler Vol 2 electromagnetism maxwell equations.pdf", 1),
    ("acrord32.exe Wangsness Campos Electromagneticos problemas tema 3.pdf", 1),
    ("sumatrapdf.exe Linear Algebra Done Wrong Sergei Treil.pdf", 1),
    ("acrobat.exe Hoja 5 Electromagnetismo soluciones.pdf", 1),
    ("acrobat.exe Problemas Tema 04 Quantum Mechanics.pdf", 1),
    ("sumatrapdf.exe Apuntes Calculo Varias Variables.pdf", 1),
    ("acrobat.exe Mecanica Clasica Lagrangian Hamiltonian notes.pdf", 1),
    ("sumatrapdf.exe EDOs hoja 3 segundo orden ecuaciones diferenciales.pdf", 1),
    ("acrobat.exe Informe Practica 7 Tecnicas Experimentales.pdf", 1),
    ("texstudio.exe ApuntesFF2Corregidos.tex LaTeX pdflatex", 1),
    ("texmaker.exe informe_practica.tex LaTeX compile", 1),
    ("brave.exe overleaf.com Overleaf Online LaTeX Editor", 1),
    ("msedge.exe overleaf.com project Electromagnetismo informe", 1),
    ("code.exe main.cpp Visual Studio Code Practica11", 1),
    ("code.exe analysis.py Visual Studio Code matplotlib", 1),
    ("cursor.exe ml_judge.py Cursor Python workspace", 1),
    ("pycharm64.exe differential_equations.py PyCharm", 1),
    ("clion64.exe matrix_solver.cpp CLion C++", 1),
    ("matlab.exe MATLAB R2024a ode45 plot script", 1),
    ("octave-gui.exe GNU Octave eigenvalues", 1),
    ("mathematica.exe Wolfram Mathematica integral symbolic", 1),
    ("anki.exe Anki Electromagnetism flashcards deck", 1),
    ("obsidian.exe Obsidian Quantum Mechanics notes theorem", 1),
    ("notion.exe Notion Semester Notes Methods I", 1),
    ("onenote.exe OneNote Derivations Mechanics lecture", 1),
    ("zotero.exe Zotero physics research papers bibliography", 1),
    ("winword.exe Practica Laboratorio informe Word", 1),
    ("excel.exe datos experimentales regresion lineal incertidumbre", 1),
    ("windowsterminal.exe python pytest gcc build", 1),
    ("powershell.exe g++ main.cpp pdflatex informe.tex", 1),
    ("brave.exe arxiv.org quantum mechanics paper pdf", 1),
    ("brave.exe scholar.google.com dielectric constant measurement", 1),
    ("brave.exe ocw.mit.edu MIT OpenCourseWare 8.02 Electricity and Magnetism", 1),
    ("brave.exe khanacademy.org multivariable calculus divergence theorem", 1),
    ("brave.exe brilliant.org linear algebra eigenvectors practice", 1),
    ("brave.exe math.stackexchange.com prove rank nullity theorem", 1),
    ("brave.exe physics.stackexchange.com gauss law spherical shell", 1),
    ("brave.exe stackoverflow.com numpy solve linear system eigenvalues", 1),
    ("brave.exe docs.python.org Python 3.12 Documentation", 1),
    ("brave.exe cppreference.com std::vector reference", 1),
    ("brave.exe wolframalpha.com integral x^2 exp(-x) dx", 1),
    ("brave.exe desmos.com graphing calculator parametric curve", 1),
    ("brave.exe wikipedia.org Maxwell equations Wikipedia", 1),
    ("brave.exe wikipedia.org Euler Lagrange equation mechanics", 1),
    ("brave.exe wikipedia.org Fourier transform mathematical derivation", 1),
    ("brave.exe coursera.org Machine Learning specialization lecture", 1),
    ("brave.exe edx.org Differential Equations MITx", 1),
    ("brave.exe campusvirtual.uam.es Moodle assignment submission", 1),
    ("msedge.exe moodle examen parcial Fisica II ejercicios", 1),
    ("brave.exe canvas.edu homework problem set PDF", 1),
    ("brave.exe quizlet.com physics formulas flashcards", 1),
    ("brave.exe github.com pytorch examples linear regression", 1),
    ("brave.exe youtube.com 3Blue1Brown Essence of linear algebra", 1),
    ("brave.exe youtube.com MIT 8.01 Classical Mechanics Walter Lewin lecture", 1),
    ("brave.exe youtube.com Organic Chemistry Tutor calculus integration by parts", 1),
    ("brave.exe youtube.com Professor Leonard Differential Equations lecture", 1),
    ("brave.exe youtube.com Electromagnetism Maxwell Equations tutorial derivation", 1),
    ("brave.exe youtube.com Quantum Mechanics Schrodinger equation lecture", 1),
    ("brave.exe youtube.com Physics exam problems solved kinematics", 1),
    ("brave.exe youtube.com Stanford CS229 Machine Learning Lecture", 1),
    ("brave.exe chatgpt.com explain Stoke theorem proof step by step", 1),
    ("brave.exe claude.ai solve Lagrange multiplier problem check derivation", 1),
    ("brave.exe gemini.google.com physics exam practice error propagation", 1),
    ("brave.exe mathworks.com MATLAB documentation ode45", 1),
    ("msedge.exe arxiv.org condensed matter physics pdf", 1),
    ("msedge.exe overleaf.com lab report error analysis LaTeX", 1),
    ("brave.exe docs.scipy.org scipy.integrate solve_ivp", 1),
    ("brave.exe pytorch.org tutorials tensor autograd", 1),
    ("brave.exe symbolab.com Laplace transform step by step", 1),
    ("brave.exe libgen.is textbook classical mechanics pdf", 1),
    ("brave.exe hyperphysics.phy-astr.gsu.edu Biot Savart law", 1),
    ("brave.exe feynmanlectures.caltech.edu Volume II electromagnetism", 1),
    ("brave.exe pauls online math notes calculus III", 1),
    ("sumatrapdf.exe Formulario QM Tema 4 exam cheat sheet", 1),
    # --- DISTRACTION (0) ---
    ("brave.exe youtube.com MrBeast $1000000 challenge", 0),
    ("brave.exe youtube.com/shorts funny cats viral shorts", 0),
    ("brave.exe youtube.com GTA 6 trailer reaction gameplay", 0),
    ("brave.exe youtube.com Minecraft survival episode 12", 0),
    ("brave.exe youtube.com Valorant highlights clutch compilation", 0),
    ("brave.exe youtube.com Joe Rogan Experience podcast clip", 0),
    ("brave.exe youtube.com football highlights goals Champions League", 0),
    ("brave.exe youtube.com top 10 movie endings explained", 0),
    ("brave.exe youtube.com iPhone unboxing review tech vlog", 0),
    ("brave.exe youtube.com stand up comedy special clips", 0),
    ("brave.exe youtube.com mukbang street food vlog", 0),
    ("brave.exe youtube.com streamer drama exposed", 0),
    ("brave.exe youtube.com official music video lyrics", 0),
    ("brave.exe youtube.com workout prank compilation", 0),
    ("brave.exe instagram.com Instagram Reels feed", 0),
    ("brave.exe instagram.com Direct messages stories", 0),
    ("brave.exe tiktok.com TikTok For You scrolling", 0),
    ("brave.exe x.com Home timeline memes trending", 0),
    ("brave.exe twitter.com Twitter feed viral thread", 0),
    ("brave.exe reddit.com r/memes r/AskReddit r/gaming", 0),
    ("brave.exe reddit.com r/funny home feed scrolling", 0),
    ("brave.exe netflix.com Watch Breaking Bad Netflix", 0),
    ("brave.exe disneyplus.com Star Wars movie streaming", 0),
    ("brave.exe primevideo.com Amazon Prime Video series", 0),
    ("brave.exe twitch.tv live stream gaming esports", 0),
    ("brave.exe kick.com livestream chat gambling", 0),
    ("brave.exe facebook.com Facebook feed notifications", 0),
    ("brave.exe snapchat.com Snapchat web chat", 0),
    ("brave.exe pinterest.com Pinterest outfit ideas", 0),
    ("brave.exe 9gag.com funny memes gifs", 0),
    ("brave.exe store.steampowered.com Steam Store summer sale", 0),
    ("brave.exe amazon.es gaming headset keyboard shopping", 0),
    ("brave.exe amazon.com sneakers checkout cart", 0),
    ("brave.exe aliexpress.com cheap gadgets shopping", 0),
    ("brave.exe espn.com live NBA scores highlights", 0),
    ("brave.exe web.whatsapp.com WhatsApp group chat memes", 0),
    ("whatsapp.exe WhatsApp desktop chat friends", 0),
    ("discord.exe Discord gaming voice chat server", 0),
    ("steam.exe Steam Library Launch game", 0),
    ("epicgameslauncher.exe Epic Games Fortnite", 0),
    ("riotclientux.exe League of Legends Valorant client", 0),
    ("cs2.exe Counter-Strike 2", 0),
    ("minecraft.exe Minecraft launcher", 0),
    ("spotify.exe Spotify playlist browse", 0),
    ("telegram.exe Telegram chat channels", 0),
    ("explorer.exe Program Manager Desktop blank", 0),
    ("explorer.exe File Explorer Downloads photos memes", 0),
    ("msedge.exe youtube.com/shorts endless scroll", 0),
    ("msedge.exe instagram.com stories reels", 0),
    ("msedge.exe netflix.com Home browse movies", 0),
    ("msedge.exe reddit.com r/nba playoffs thread", 0),
    ("brave.exe chess.com blitz 3+0 match play", 0),
    ("brave.exe lichess.org bullet tournament", 0),
    ("brave.exe ebay.es auctions watch deals", 0),
    ("brave.exe youtube.com sneaker collection tour vlog", 0),
    ("brave.exe youtube.com tier list anime rankings", 0),
    ("brave.exe youtube.com reaction video drama", 0),
    ("brave.exe imdb.com best action movies list", 0),
    ("brave.exe zara.com online clothing shop", 0),
    ("brave.exe marca.com Real Madrid football news", 0),
]

BROWSER_EXES = {
    "brave.exe",
    "msedge.exe",
    "chrome.exe",
    "firefox.exe",
    "opera.exe",
    "vivaldi.exe",
    "arc.exe",
}

STUDY_KEYWORDS_RE = re.compile(
    r"\b(lecture|tutorial|derivation|proof|theorem|calculus|algebra|physics|electromagnet|"
    r"quantum|mechanics|differential|equation|integral|matrix|eigen|latex|tex|pdf|paper|"
    r"arxiv|exercise|problem set|hoja|apuntes|practica|informe|exam|parcial|ordinaria|"
    r"python|c\+\+|matlab|octave|algorithm|homework|course|mit|ocw|3blue1brown|flashcard)\b",
    re.IGNORECASE,
)


def extract_domain(url: str) -> str:
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = (parsed.path or "").lower()
        if host == "youtube.com" and path.startswith("/shorts"):
            return "youtube.com/shorts"
        return host
    except Exception:
        return ""


@dataclass
class VisionResult:
    called: bool = False
    studying: bool | None = None
    desk_studying: bool | None = None
    on_phone: bool = False
    confidence: float = 0.0
    reason: str = ""
    label: str = "OFF"


class StudyMLJudge:
    """Hybrid TF-IDF + LogisticRegression classifier fused with rules, webcam desk-presence, and optional Vision LLM."""

    def __init__(self, model_path: str | Path = "data/study_model.joblib") -> None:
        self.model_path = Path(model_path)
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._pipeline: Pipeline | None = None
        self.training_count: int = 0
        self._last_vision_ts: float = 0.0
        self._last_vision_result = VisionResult()
        self.load_or_train([])

    def load_or_train(self, extra_feedback: list[tuple[str, int]]) -> None:
        with self._lock:
            if self.model_path.exists() and not extra_feedback:
                try:
                    bundle = joblib.load(self.model_path)
                    self._pipeline = bundle["pipeline"]
                    self.training_count = int(bundle.get("count", len(BUILTIN_TRAINING_SAMPLES)))
                    return
                except Exception:
                    pass
            self.retrain(extra_feedback)

    def retrain(self, extra_feedback: list[tuple[str, int]]) -> dict[str, Any]:
        with self._lock:
            samples = list(BUILTIN_TRAINING_SAMPLES) + list(extra_feedback)
            texts = [t for t, _ in samples]
            labels = [int(y) for _, y in samples]
            pipeline = Pipeline(
                [
                    (
                        "tfidf",
                        TfidfVectorizer(
                            ngram_range=(1, 2),
                            min_df=1,
                            sublinear_tf=True,
                            max_features=5000,
                            token_pattern=r"(?u)\b[\w.+/#-]{2,}\b",
                        ),
                    ),
                    (
                        "clf",
                        LogisticRegression(
                            C=3.0,
                            max_iter=1000,
                            class_weight="balanced",
                        ),
                    ),
                ]
            )
            pipeline.fit(texts, labels)
            self._pipeline = pipeline
            self.training_count = len(samples)
            joblib.dump(
                {"pipeline": pipeline, "count": self.training_count},
                self.model_path,
            )
            return {"training_samples": self.training_count}

    def predict_text_probability(self, text: str) -> float:
        with self._lock:
            if not self._pipeline or not text.strip():
                return 0.5
            proba = self._pipeline.predict_proba([text])[0]
            return float(proba[1])

    def _build_feature_text(
        self,
        app_name: str,
        window_title: str,
        tab_url: str,
        tab_title: str,
        tab_domain: str,
    ) -> str:
        parts = [
            app_name.strip(),
            window_title.strip(),
            tab_domain.strip(),
            tab_title.strip(),
            tab_url.replace("://", " ").replace("/", " ").replace("?", " ").replace("=", " ").strip(),
        ]
        return " ".join(p for p in parts if p)

    def _match_domain_list(self, patterns: list[str], domain: str, url_low: str) -> str:
        dom = (domain or "").strip().lower()
        for item in patterns:
            pat = item.strip().lower()
            if not pat:
                continue
            # Path-scoped rule (e.g. "youtube.com/shorts")
            if "/" in pat:
                if pat in url_low:
                    return pat
            # Prefix rule (e.g. "amazon.", "ebay.")
            elif pat.endswith("."):
                if dom.startswith(pat) or f".{pat}" in dom:
                    return pat
            # Exact token without dot (e.g. "canvas", "moodle", "pdf")
            elif "." not in pat:
                if pat == "pdf":
                    if url_low.endswith(".pdf") or ".pdf?" in url_low:
                        return pat
                elif dom == pat or f".{pat}" in dom or f"{pat}." in dom:
                    return pat
            # Full host rule (e.g. "x.com" must NOT match "netflix.com" or "latex.com")
            else:
                if dom == pat or dom.endswith("." + pat):
                    return pat
        return ""

    def _match_app_list(self, apps: list[str], app_low: str) -> str:
        for item in apps:
            norm = item.strip().lower()
            if not norm:
                continue
            if app_low == norm or (not norm.endswith(".exe") and norm in app_low):
                return norm
        return ""

    def _should_call_vision(self, vision: VisionConfig, base_prob: float, now_ts: float) -> bool:
        if not vision.enabled or vision.provider == "none" or not vision.api_key.strip():
            return False
        elapsed = now_ts - self._last_vision_ts
        if elapsed >= vision.interval_seconds:
            return True
        if 0.30 <= base_prob <= 0.72 and elapsed >= 25:
            return True
        return False

    def _call_vision_llm(
        self,
        vision: VisionConfig,
        screen_jpeg: bytes,
        webcam_jpeg: bytes,
        tracking_mode: str,
    ) -> VisionResult:
        prompt = (
            "You are a strict university study judge. Analyze the attached screenshot"
            + (" and webcam frame" if webcam_jpeg and tracking_mode == "screen_and_webcam" else "")
            + ". Determine if the student is genuinely studying (textbooks, math/physics/CS lectures, code, LaTeX, notes, problem sets, active desk writing) "
            "vs distracted (gaming, social media, entertainment video, shopping, chatting, phone scrolling, away from desk). "
            'Respond ONLY with raw JSON: {"studying": true/false, "desk_studying": true/false, "on_phone": true/false, "confidence": 0.0-1.0, "reason": "short phrase"}'
        )

        try:
            raw_text = ""
            if vision.provider == "gemini":
                parts: list[dict[str, Any]] = [{"text": prompt}]
                if screen_jpeg:
                    parts.append(
                        {
                            "inline_data": {
                                "mime_type": "image/jpeg",
                                "data": base64.b64encode(screen_jpeg).decode("ascii"),
                            }
                        }
                    )
                if webcam_jpeg and tracking_mode == "screen_and_webcam":
                    parts.append(
                        {
                            "inline_data": {
                                "mime_type": "image/jpeg",
                                "data": base64.b64encode(webcam_jpeg).decode("ascii"),
                            }
                        }
                    )
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{vision.model}:generateContent?key={vision.api_key.strip()}"
                )
                resp = requests.post(
                    url,
                    json={
                        "contents": [{"parts": parts}],
                        "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
                    },
                    timeout=20,
                )
                resp.raise_for_status()
                data = resp.json()
                raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
            elif vision.provider == "openai":
                content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
                if screen_jpeg:
                    b64 = base64.b64encode(screen_jpeg).decode("ascii")
                    content.append(
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
                    )
                if webcam_jpeg and tracking_mode == "screen_and_webcam":
                    b64 = base64.b64encode(webcam_jpeg).decode("ascii")
                    content.append(
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
                    )
                resp = requests.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {vision.api_key.strip()}"},
                    json={
                        "model": vision.model or "gpt-4o-mini",
                        "temperature": 0.0,
                        "messages": [{"role": "user", "content": content}],
                    },
                    timeout=20,
                )
                resp.raise_for_status()
                raw_text = resp.json()["choices"][0]["message"]["content"]
            else:
                return VisionResult(called=False, label="OFF")

            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE)
            parsed = json.loads(cleaned)
            studying = bool(parsed.get("studying", False))
            desk = bool(parsed.get("desk_studying", False))
            on_phone = bool(parsed.get("on_phone", False))
            conf = float(parsed.get("confidence", 0.5))
            reason = str(parsed.get("reason", "vision check"))[:120]
            label = "PHONE" if on_phone else ("DESK" if desk and not studying else ("STUDY" if studying else "DISTRACTED"))
            return VisionResult(
                called=True,
                studying=studying,
                desk_studying=desk,
                on_phone=on_phone,
                confidence=conf,
                reason=reason,
                label=label,
            )
        except Exception as exc:
            return VisionResult(called=True, label="ERROR", reason=f"vision error: {exc}"[:100])

    def evaluate(
        self,
        *,
        config: AppConfig,
        app_name: str,
        window_title: str,
        browser: BrowserTelemetry | None,
        idle_seconds: float,
        screen: ScreenSample,
        webcam: WebcamSample | None,
        tracking_mode: str,
        allow_vision: bool = True,
        now_ts: float | None = None,
    ) -> EvaluationSample:
        now_ts = time.time() if now_ts is None else now_ts
        app_low = (app_name or "").strip().lower()
        win_low = (window_title or "").strip().lower()

        tab_url = ""
        tab_title = ""
        tab_domain = ""
        if browser is not None and (app_low in BROWSER_EXES or not app_low):
            tab_url = browser.url or ""
            tab_title = browser.title or ""
            tab_domain = (browser.domain or extract_domain(tab_url)).lower()

        url_low = tab_url.lower()
        title_low = tab_title.lower()
        haystacks = [tab_domain, url_low, title_low, win_low, app_low]

        # 1. Explicit blocklist / allowlist check (host-boundary safe)
        blocked_hit = self._match_domain_list(config.distraction_domains_blocklist, tab_domain, url_low)
        if not blocked_hit and app_low in {"discord.exe", "steam.exe", "whatsapp.exe", "epicgameslauncher.exe", "cs2.exe"}:
            blocked_hit = app_low

        study_domain_hit = self._match_domain_list(config.study_domains_allowlist, tab_domain, url_low)
        study_app_hit = self._match_app_list(config.study_apps, app_low)

        feature_text = self._build_feature_text(app_low, win_low, url_low, title_low, tab_domain)
        ml_prob = self.predict_text_probability(feature_text)

        if blocked_hit:
            score = 0.02
            reason_prefix = f"blocklist:{blocked_hit}"
        elif study_domain_hit:
            score = max(ml_prob, 0.88)
            reason_prefix = f"study_domain:{study_domain_hit}"
        elif study_app_hit:
            score = max(ml_prob, 0.90)
            reason_prefix = f"study_app:{study_app_hit}"
        else:
            # Slight nudge when browser/text looks high edge-density or matches study keywords
            score = ml_prob
            if STUDY_KEYWORDS_RE.search(feature_text):
                score = min(0.98, score + 0.14)
            reason_prefix = "ml"

        # 2. Optional Vision LLM check
        vision_res = self._last_vision_result if (now_ts - self._last_vision_ts < max(config.vision.interval_seconds * 1.5, 90)) else VisionResult(label="OFF")
        if not (config.vision.enabled and config.vision.provider != "none" and config.vision.api_key.strip()):
            vision_res = VisionResult(label="OFF")
        elif allow_vision and self._should_call_vision(config.vision, score, now_ts):
            self._last_vision_ts = now_ts
            vision_res = self._call_vision_llm(
                config.vision,
                screen.jpeg_bytes,
                webcam.jpeg_bytes if webcam else b"",
                tracking_mode,
            )
            self._last_vision_result = vision_res

        # 3. Screen + Webcam Fusion
        webcam_checked = bool(webcam and webcam.available)
        face_detected = bool(webcam and webcam.available and webcam.face_detected)
        eye_count = int(webcam.eye_count) if (webcam and webcam.available) else 0
        desk_motion = float(webcam.desk_motion) if (webcam and webcam.available) else 0.0
        brightness = float(webcam.brightness) if (webcam and webcam.available) else 0.0
        vision_present_prob = float(webcam.present_prob) if (webcam and webcam.available) else 0.0
        vision_desk_prob = float(webcam.desk_prob) if (webcam and webcam.available) else 0.0
        if webcam_checked and vision_present_prob == 0.0 and brightness > 15.0:
            # Backwards-compat for simple WebcamSample mocks setting only face_detected/desk_motion
            if face_detected or desk_motion > 0.0:
                vision_present_prob = min(0.95, (0.65 if face_detected else 0.0) + min(0.4, desk_motion / 12.0))
                vision_desk_prob = min(0.95, (0.55 if face_detected else 0.0) + min(0.5, desk_motion / 10.0))
        local_desk_present = bool(webcam_checked and brightness > 15.0 and (face_detected or desk_motion > 4.0))

        is_studying = False
        credit_mode = "NONE"
        reason = ""

        # Hard veto if Vision LLM saw phone scrolling
        if vision_res.on_phone and vision_res.confidence >= 0.55:
            is_studying = False
            credit_mode = "NONE"
            reason = f"vision veto: phone detected ({vision_res.reason})"
        elif blocked_hit:
            is_studying = False
            credit_mode = "NONE"
            reason = f"blocked distraction ({blocked_hit})"
        elif vision_res.studying is False and vision_res.desk_studying is False and vision_res.confidence >= 0.65:
            is_studying = False
            credit_mode = "NONE"
            reason = f"vision veto: {vision_res.reason}"
        else:
            screen_active = (idle_seconds < config.idle_threshold_seconds) or (screen.screen_delta > 1.5) or face_detected
            screen_looks_study = (score >= 0.55) or (vision_res.studying is True and vision_res.confidence >= 0.60)

            if screen_looks_study and screen_active:
                is_studying = True
                credit_mode = "SCREEN"
                reason = f"{reason_prefix} p={score:.2f} active"
            elif tracking_mode == "screen_and_webcam" and score >= 0.35:
                # Allow offline/paper/desk studying credit when screen isn't an active distraction
                vision_desk_ok = bool(vision_res.desk_studying is True and not vision_res.on_phone)
                if vision_desk_ok or local_desk_present:
                    is_studying = True
                    credit_mode = "WEBCAM_DESK"
                    reason = (
                        f"webcam desk study (vision: {vision_res.reason})"
                        if vision_desk_ok
                        else f"webcam desk presence (face={face_detected}, motion={desk_motion:.1f})"
                    )
                else:
                    is_studying = False
                    credit_mode = "NONE"
                    reason = f"idle {int(idle_seconds)}s & no desk presence"
            else:
                is_studying = False
                credit_mode = "NONE"
                if score < 0.55:
                    reason = f"{reason_prefix} distraction p={score:.2f}"
                else:
                    reason = f"idle {int(idle_seconds)}s (no webcam desk credit)"

        # Combined calibrated study probability (0.00 - 1.00)
        if blocked_hit or (vision_res.on_phone and vision_res.confidence >= 0.55):
            combined_prob = 0.02
        elif tracking_mode == "screen_and_webcam" and webcam_checked:
            if score >= 0.55:
                combined_prob = 0.65 * score + 0.35 * vision_desk_prob
            elif score >= 0.35:
                combined_prob = 0.35 * score + 0.65 * vision_desk_prob
            else:
                combined_prob = 0.85 * score + 0.15 * vision_desk_prob
        else:
            combined_prob = score if idle_seconds < config.idle_threshold_seconds else score * 0.35
        combined_prob = max(0.01, min(0.99, combined_prob))

        distraction_source = ""
        if not is_studying:
            if vision_res.on_phone:
                distraction_source = "phone (webcam)"
            elif blocked_hit:
                distraction_source = blocked_hit
            elif tab_domain:
                distraction_source = tab_domain
            elif app_low:
                distraction_source = app_low
            else:
                distraction_source = "away/idle"

        return EvaluationSample(
            timestamp=utc_now_iso(),
            app_name=app_low,
            window_title=window_title[:160],
            tab_url=tab_url[:280],
            tab_title=tab_title[:160],
            tab_domain=tab_domain,
            idle_seconds=round(idle_seconds, 1),
            screen_delta=screen.screen_delta,
            edge_density=screen.edge_density,
            webcam_available=webcam_checked,
            webcam_checked=webcam_checked,
            face_detected=face_detected,
            desk_motion=desk_motion,
            webcam_brightness=brightness,
            eye_count=eye_count,
            vision_present_prob=round(vision_present_prob, 3),
            vision_desk_prob=round(vision_desk_prob, 3),
            ml_probability=round(score, 3),
            combined_probability=round(combined_prob, 3),
            vision_verdict=vision_res.label,
            is_studying=is_studying,
            credit_mode=credit_mode,  # type: ignore[arg-type]
            reason=reason,
            distraction_source=distraction_source,
        )
