
"""Legacy local IndicTrans2 experiment, not used by the FastAPI application.

Production typed translation now uses the opt-in Google Cloud Translation v3
adapter in ``app.translation``. This script is retained only for historical
comparison and is never invoked by automated application tests.
"""

MODEL_PATH = "models/indictrans2-indic-en-dist-200M"

LANGUAGES = {
    "tamil": "tam_Taml",
    "hindi": "hin_Deva",
    "malayalam": "mal_Mlym",
    "telugu": "tel_Telu",
}


def load_translation_model():
    """Load the translation model once."""

    # Keep this retained historical experiment from importing heavyweight local
    # model dependencies during application/test collection.
    import torch
    from IndicTransToolkit import IndicProcessor
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

    print("Loading IndicTrans2 model...")

    tokenizer = AutoTokenizer.from_pretrained(
        MODEL_PATH,
        trust_remote_code=True,
    )

    model = AutoModelForSeq2SeqLM.from_pretrained(
        MODEL_PATH,
        trust_remote_code=True,
    )

    model.eval()

    processor = IndicProcessor(inference=True)

    return tokenizer, model, processor


def translate_complaint(
    complaint: str,
    source_language: str,
    tokenizer,
    model,
    processor,
    target_language: str = "eng_Latn",
):
    """Translate a native-script complaint into English."""

    batch = processor.preprocess_batch(
        [complaint],
        src_lang=source_language,
        tgt_lang=target_language,
    )

    inputs = tokenizer(
        batch,
        return_tensors="pt",
        padding=True,
        truncation=True,
    )

    with torch.inference_mode():
        generated = model.generate(
            **inputs,
            max_length=128,
            num_beams=5,
        )

    decoded = tokenizer.batch_decode(
        generated,
        skip_special_tokens=True,
    )

    translations = processor.postprocess_batch(
        decoded,
        lang=target_language,
    )

    return translations[0]


def main():
    tokenizer, model, processor = load_translation_model()

    test_cases = [
        {
            "language": "tamil",
            "complaint": "B பிளாக்கில் லிஃப்ட் மூன்று நாட்களாக வேலை செய்யவில்லை.",
        },
        {
            "language": "hindi",
            "complaint": "सी ब्लॉक में कल से पानी नहीं आ रहा है।",
        },
        {
            "language": "malayalam",
            "complaint": "എ ബ്ലോക്കിൽ ലിഫ്റ്റ് പ്രവർത്തിക്കുന്നില്ല.",
        },
        {
            "language": "telugu",
            "complaint": "డి బ్లాక్‌లో నీళ్లు రావడం లేదు.",
        },
    ]

    for case in test_cases:
        language = case["language"]
        complaint = case["complaint"]

        translation = translate_complaint(
            complaint=complaint,
            source_language=LANGUAGES[language],
            tokenizer=tokenizer,
            model=model,
            processor=processor,
        )

        print(f"\nLanguage: {language}")
        print(f"Original: {complaint}")
        print(f"Translation: {translation}")


if __name__ == "__main__":
    main()
