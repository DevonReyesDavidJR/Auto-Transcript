"""On-device Chinese to Thai translation and macOS speech synthesis."""

from functools import lru_cache
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata
from threading import Lock

from backend.models import Segment, THAI_VOICES
from backend.pipeline.timing import count_base_chars
from backend.providers.ai.base import TranslationProvider, TTSProvider

_MODEL = "translate-studio/Hunyuan-MT3-1.8B-8bit-MLX"
_REVISION = "30ae53d9c1c7cc157c81ce999f1e38f83dd4c285"
_lock = Lock()


@lru_cache(maxsize=1)
def _load():
    from huggingface_hub import snapshot_download
    from mlx_lm import load

    folder = snapshot_download(_MODEL, revision=_REVISION, local_files_only=True)
    return load(folder)


def _translate(text: str, attempt: int) -> str:
    from mlx_lm import generate
    from mlx_lm.sample_utils import make_sampler

    # Tencent's documented instruction and terminology templates.
    terms = "\n".join(f"{zh} 翻译成 {th}" for zh, th in _glossary(text).items())
    style = ["", "译文要简短口语化，", "译文要尽可能简短，只保留关键信息，"][attempt]
    instruction = f"将以下文本翻译为泰语，{style}注意只需要输出翻译后的结果，不要额外解释：\n\n{text}"
    if terms:
        instruction = f"参考下面的翻译：\n{terms}\n\n{instruction}"
    # The MLX conversion ships without the base model's chat template.
    prompt = f"<｜hy_begin▁of▁sentence｜><｜hy_User｜>{instruction}<｜hy_Assistant｜>"
    with _lock:
        model, tokenizer = _load()
        return generate(model, tokenizer, prompt=prompt, max_tokens=256, verbose=False,
                        sampler=make_sampler(temp=0.7 if attempt else 0.0, top_p=0.9)).strip()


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
# Prompt hints only: the model still translates the whole sentence.
_TERMS = {
    "五花肉": "หมูสามชั้น", "排骨": "ซี่โครงหมู", "羊排": "ซี่โครงแกะ", "驴肉": "เนื้อลา",
    "牛肉干": "เนื้อวัวอบแห้ง", "虾仁": "กุ้งแกะเปลือก", "海米": "กุ้งแห้ง", "皮皮虾": "กั้ง",
    "带鱼": "ปลาดาบ", "蛋黄": "ไข่แดง", "干豆腐": "เต้าหู้แผ่น",
    "豆角": "ถั่วฝักยาว", "四季豆": "ถั่วแขก", "丝瓜": "บวบ", "冬瓜": "ฟัก",
    "白菜": "ผักกาดขาว", "辣白菜": "กิมจิ", "土豆": "มันฝรั่ง", "地瓜": "มันเทศ",
    "茄子": "มะเขือยาว", "西红柿": "มะเขือเทศ", "萝卜": "หัวไชเท้า", "胡萝卜": "แครอท",
    "洋葱": "หอมใหญ่", "蒜苗": "ต้นกระเทียม", "香菜": "ผักชี", "木耳": "เห็ดหูหนู",
    "香菇": "เห็ดหอม", "玉米": "ข้าวโพด", "八角": "โป๊ยกั๊ก", "椒盐": "พริกเกลือ",
    "料酒": "เหล้าจีน", "醋": "น้ำส้มสายชู", "淀粉": "แป้งมัน", "面粉": "แป้งสาลี",
    "豆瓣酱": "เต้าเจี้ยวพริก", "焯水": "ลวก", "冷水下锅": "ใส่ลงหม้อตั้งแต่น้ำเย็น",
    "出锅": "ตักขึ้นจากกระทะ", "大火": "ไฟแรง", "中火": "ไฟกลาง", "小火": "ไฟอ่อน",
    "四川": "เสฉวน", "麻辣": "หมาล่า", "红烧": "ตุ๋นซีอิ๊ว", "干炸": "ทอดกรอบ",
    "油焖": "อบน้ำมัน", "油淋": "ราดน้ำมันร้อน", "油泼": "ราดน้ำมันร้อน",
    "花生": "ถั่วลิสง", "花生米": "ถั่วลิสง", "酒鬼花生": "ถั่วลิสงทอดหมาล่า",
    "鸡翅": "ปีกไก่", "鸡胗": "กึ๋นไก่", "鸡米花": "ไก่ป๊อป", "肥肠": "ไส้หมู",
    "肉沫": "หมูสับ", "棒骨": "กระดูกขาหมู", "猪排": "หมูชุบแป้งทอด", "猪皮冻": "วุ้นหนังหมู",
    "午餐肉": "หมูกระป๋อง", "黄牛肉": "เนื้อวัว", "羊肉": "เนื้อแกะ", "驼峰": "โหนกอูฐ",
    "大虾": "กุ้งตัวใหญ่", "小龙虾": "กุ้งเครย์ฟิช", "鱼杂": "เครื่องในปลา",
    "奶茶": "ชานม", "锅茶": "ชาหม้อ", "饺子": "เกี๊ยว", "蒸饺": "เกี๊ยวนึ่ง",
    "牛肉面": "บะหมี่เนื้อ", "炒面": "บะหมี่ผัด", "打卤面": "บะหมี่ราดซอสข้น",
    "葱油拌面": "บะหมี่คลุกน้ำมันต้นหอม", "粉条": "วุ้นเส้น", "土豆丝": "มันฝรั่งเส้น",
    "茄盒": "มะเขือยาวสอดไส้ทอด", "梅菜扣肉": "หมูสามชั้นนึ่งผักดองแห้ง",
    "四喜丸子": "ลูกชิ้นหมูสี่มงคล", "丸子": "ลูกชิ้น", "蒸蛋": "ไข่ตุ๋น",
    "乡巴佬鸡蛋": "ไข่พะโล้", "紫菜": "สาหร่าย", "蛋花汤": "ซุปไข่", "凉拌菜": "ยำแบบจีน",
    "蘑菇": "เห็ด", "鲜蘑": "เห็ดสด", "香椿": "ยอดเซียงชุน", "山药": "ฮ่วยซัว",
    "凤梨": "สับปะรด", "腊八蒜": "กระเทียมดองล่าปา", "萝卜干": "หัวไชเท้าแห้ง",
    "酸辣白菜": "ผักกาดขาวผัดเปรี้ยวเผ็ด", "糖雪球": "ซานจาเคลือบน้ำตาล",
    "猪下水": "เครื่องในหมู", "下水": "เครื่องใน", "猪杂": "เครื่องในหมู", "猪腰": "ไตหมู",
    "大肠包小肠": "ไส้กรอกห่อไส้ข้าวเหนียว", "大肠": "ไส้ใหญ่", "灌肠": "ทำไส้กรอก",
    "鱿鱼": "ปลาหมึก", "肉食": "เมนูเนื้อ", "自助": "บุฟเฟต์", "小吃摊": "ร้านสตรีทฟู้ด",
    "稻壳": "แกลบ", "焖": "อบ", "扒皮": "แกะเปลือก",
}


def _glossary(text: str) -> dict[str, str]:
    """Known terms in text, longest first so 洋葱 (onion) never also hints 葱 (scallion)."""
    known = {**_DISHES, **_INGREDIENTS, **_TERMS}
    found = {}
    for zh in sorted(known, key=len, reverse=True):
        if zh in text:
            found[zh] = known[zh]
            text = text.replace(zh, " ")
    return found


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


# Whisper sometimes returns Traditional characters, which the glossary and currency checks would miss.
# shortcut: covers only characters used in the tables above, use OpenCC if captions need full conversion.
_SIMPLIFIED = str.maketrans(
    "雞醬鹽豬紅燒鍋宮蔥帶魚黃驢蝦龍凍鮮蘿蔔絲條麵餃駝腸澱雜乾燜潑鳳藥臘涼韓幣歐銖鄉蠔",
    "鸡酱盐猪红烧锅宫葱带鱼黄驴虾龙冻鲜萝卜丝条面饺驼肠淀杂干焖泼凤药腊凉韩币欧铢乡蚝",
)


def translate_text(text: str, attempt: int = 0) -> str:
    text = text.translate(_SIMPLIFIED)
    translated = _culinary_phrase(text) or _translate(text, attempt)
    # Normalize decomposed Thai sara am for Kanya.
    translated = unicodedata.normalize("NFC", translated).replace("ํา", "ำ")
    if not re.search("[ก-ฮ]", translated) or re.search("[一-鿿\ufffd]", translated):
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

    def shorten(self, segment: Segment, attempt: int, limit: float) -> str:
        """Return the fullest version within limit base characters, or the shortest one found."""
        # The model ignores length instructions, so sample several versions.
        versions = [segment.th_text]
        for _ in range(6):
            try:
                versions.append(translate_text(segment.zh_text, attempt))
            except ValueError:
                continue
        fitting = [v for v in versions if count_base_chars(v) <= limit]
        return max(fitting, key=count_base_chars) if fitting else min(versions, key=count_base_chars)


def encode_trimmed(source: Path, output: Path, filters: str = "") -> None:
    """Encode speech without leading and trailing silence, which would eat into its time slot."""
    trim = "silenceremove=start_periods=1:start_threshold=-55dB:start_silence=0.03"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(source), "-af",
         f"{filters}{trim},areverse,{trim},areverse", "-b:a", "128k", str(output)],
        check=True, timeout=90,
    )


class KanyaTTS(TTSProvider):
    def __init__(self, default_voice: str = "Kanya") -> None:
        self.default_voice = default_voice

    def synthesize(self, text: str, output_path: Path, voice: str | None = None) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output_path.parent) as tmp:
            speech = Path(tmp) / "voice.aiff"
            encoded = Path(tmp) / "voice.mp3"
            subprocess.run(
                ["say", "-v", "Kanya", "-r", "205", "-o", str(speech), "-f", "-"],
                input=text, text=True, check=True, timeout=90,
            )
            pitch = THAI_VOICES.get(voice or self.default_voice, 1.0)
            # Resample to move the pitch, then restore the original speed.
            shift = "" if pitch == 1 else (
                f"aresample=44100,asetrate={round(44100 * pitch)},aresample=44100,atempo={1 / pitch:.4f},")
            encode_trimmed(speech, encoded, shift)
            encoded.replace(output_path)
        return output_path
