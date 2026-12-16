"""On-device Chinese to Thai translation and macOS speech synthesis."""

from functools import lru_cache
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata
from threading import Lock

from backend.models import Segment
from backend.providers.ai.base import TranslationProvider, TTSProvider

_MODEL = "facebook/nllb-200-distilled-600M"
_lock = Lock()


@lru_cache(maxsize=1)
def _load():
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(_MODEL, src_lang="zho_Hans", local_files_only=True)
    model = AutoModelForSeq2SeqLM.from_pretrained(_MODEL, local_files_only=True)
    return tokenizer, model.eval()


def _translate(text: str, attempt: int) -> str:
    with _lock:
        tokenizer, model = _load()
        encoded = tokenizer(text, return_tensors="pt")
        result = model.generate(
            **encoded,
            forced_bos_token_id=tokenizer.convert_tokens_to_ids("tha_Thai"),
            num_beams=(2, 4, 6)[attempt],
            length_penalty=(1.0, 0.0, -1.0)[attempt],
            no_repeat_ngram_size=3,
            max_new_tokens=256,
        )
        return tokenizer.decode(result[0], skip_special_tokens=True).strip()


# Match complete dish names or ingredient lists only. Partial replacements
# could discard quantities, negation or cooking instructions.
_DISHES = {
    "四川麻婆豆腐": "เต้าหู้ผัดพริกเสฉวน",
    "麻婆豆腐": "เต้าหู้หม่าโผ",
    "家常菜合集": "รวมเมนูอาหารทำเองที่บ้าน",
    "家常菜": "อาหารทำเองที่บ้าน",
    "宫保鸡丁": "ไก่ผัดกงเป่า",
    "红烧肉": "หมูสามชั้นตุ๋นซีอิ๊ว",
    "回锅肉": "หมูผัดสองครั้ง",
    "西红柿炒鸡蛋": "มะเขือเทศผัดไข่",
}
_INGREDIENTS = {
    "姜": "ขิง", "生姜": "ขิง", "大蒜": "กระเทียม", "蒜": "กระเทียม",
    "葱": "ต้นหอม", "葱花": "ต้นหอมซอย", "鸡蛋": "ไข่ไก่", "辣椒": "พริก",
    "酱油": "ซีอิ๊ว", "生抽": "ซีอิ๊วขาว", "老抽": "ซีอิ๊วดำ",
    "蚝油": "น้ำมันหอย", "白糖": "น้ำตาลทราย", "盐": "เกลือ", "食盐": "เกลือ",
    "花椒": "พริกหอมเสฉวน", "豆腐": "เต้าหู้", "猪肉": "เนื้อหมู",
    "鸡肉": "เนื้อไก่", "牛肉": "เนื้อวัว", "香油": "น้ำมันงา",
}


_CURRENCIES = {
    "韩元": "วอน", "韩币": "วอน", "日元": "เยน", "人民币": "หยวน",
    "美元": "ดอลลาร์", "泰铢": "บาท", "欧元": "ยูโร",
}


def _culinary_phrase(text: str) -> str | None:
    phrase = text.strip(" ，。！")
    price = re.fullmatch(r"(一人|每人|人均)(?:只要|只需|仅需)?([0-9,]+(?:\.[0-9]+)?)(..|人民币)", phrase)
    if price and price[3] in _CURRENCIES:
        return f"คนละ {price[2]} {_CURRENCIES[price[3]]}"
    if phrase in _DISHES:
        return _DISHES[phrase]
    ingredients = re.sub("^(加入|放入|加上)", "", phrase)
    parts = re.split("[和、，]", ingredients)
    if all(part in _INGREDIENTS for part in parts):
        prefix = "ใส่" if phrase != ingredients else ""
        return prefix + "และ".join(_INGREDIENTS[part] for part in parts)
    return None


def translate_text(text: str, attempt: int = 0) -> str:
    translated = _culinary_phrase(text) or _translate(text, attempt)
    # NLLB can split Thai sara am into nikhahit and sara aa, confusing Kanya.
    translated = unicodedata.normalize("NFC", translated).replace("ํา", "ำ")
    if not re.search("[ก-ฮ]", translated) or re.search("[一-鿿]", translated):
        raise ValueError(f"Expected Thai translation for {text!r}")
    if re.search(r"(.{1,16})\1{3,}|สมัครสมาชิกฟรี|ลงทะเบียนฟรี", translated):
        raise ValueError(f"Suspect Thai translation for {text!r}")
    for currency, name in _CURRENCIES.items():
        if currency in text and name not in translated:
            raise ValueError(f"Missing currency {currency} in translation of {text!r}")
    return translated


class LocalTranslator(TranslationProvider):
    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            raise ValueError("No speech detected")
        return [s.model_copy(update={"th_text": translate_text(s.zh_text)}) for s in segments]

    def shorten(self, segment: Segment, attempt: int) -> str:
        shorter = translate_text(segment.zh_text, attempt)
        return min((segment.th_text, shorter), key=len)


class KanyaTTS(TTSProvider):
    def synthesize(self, text: str, output_path: Path, voice: str | None = None) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output_path.parent) as tmp:
            speech = Path(tmp) / "voice.aiff"
            encoded = Path(tmp) / "voice.mp3"
            subprocess.run(
                ["say", "-v", "Kanya", "-r", "205", "-o", str(speech), "-f", "-"],
                input=text, text=True, check=True, timeout=90,
            )
            trim = "silenceremove=start_periods=1:start_threshold=-55dB:start_silence=0.03"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(speech), "-af",
                 f"{trim},areverse,{trim},areverse", "-b:a", "128k", str(encoded)],
                check=True, timeout=90,
            )
            encoded.replace(output_path)
        return output_path
