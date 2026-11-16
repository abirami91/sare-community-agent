"""Local-only IndicTrans2 adapter for typed native-script intake.

Heavy ML dependencies are imported only when a supported translation is
actually requested. The loaded model is retained by this adapter instance.
"""

from pathlib import Path


LANGUAGE_CODES = {
    "tamil": "tam_Taml",
    "hindi": "hin_Deva",
    "malayalam": "mal_Mlym",
    "telugu": "tel_Telu",
    "kannada": "kan_Knda",
}

TARGET_LANGUAGE = "eng_Latn"
DEFAULT_MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "indictrans2-indic-en-dist-200M"


class TranslationUnavailableError(RuntimeError):
    """The local translator could not provide a draft; no fallback is implied."""


class IndicTrans2Translator:
    """Lazily load and reuse the local IndicTrans2 components within one process."""

    def __init__(self, model_path: Path = DEFAULT_MODEL_PATH):
        self.model_path = model_path
        self._tokenizer = None
        self._model = None
        self._processor = None

    def _load(self) -> None:
        if self._model is not None:
            return
        if not self.model_path.is_dir():
            raise TranslationUnavailableError(f"Local IndicTrans2 model is unavailable at {self.model_path}")
        try:
            import torch
            from IndicTransToolkit import IndicProcessor
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

            self._tokenizer = AutoTokenizer.from_pretrained(
                str(self.model_path), trust_remote_code=True, local_files_only=True
            )
            self._model = AutoModelForSeq2SeqLM.from_pretrained(
                str(self.model_path), trust_remote_code=True, local_files_only=True
            )
            self._model.eval()
            self._processor = IndicProcessor(inference=True)
            self._torch = torch
        except Exception as exc:  # Model/library failures are surfaced to the resident for correction.
            raise TranslationUnavailableError(f"Local IndicTrans2 translation failed to load: {exc}") from exc

    def translate_native_script(self, text: str, language: str) -> str:
        """Translate one verified native-script language into English locally."""
        source_language = LANGUAGE_CODES.get(language)
        if source_language is None:
            raise TranslationUnavailableError(f"No native-script IndicTrans2 mapping for language: {language}")
        self._load()
        try:
            batch = self._processor.preprocess_batch(
                [text], src_lang=source_language, tgt_lang=TARGET_LANGUAGE
            )
            inputs = self._tokenizer(batch, return_tensors="pt", padding=True, truncation=True)
            with self._torch.inference_mode():
                generated = self._model.generate(**inputs, max_length=128, num_beams=5)
            decoded = self._tokenizer.batch_decode(generated, skip_special_tokens=True)
            translations = self._processor.postprocess_batch(decoded, lang=TARGET_LANGUAGE)
        except Exception as exc:
            raise TranslationUnavailableError(f"Local IndicTrans2 translation failed: {exc}") from exc

        if not translations or not isinstance(translations[0], str) or not translations[0].strip():
            raise TranslationUnavailableError("Local IndicTrans2 returned no English draft")
        return translations[0]
