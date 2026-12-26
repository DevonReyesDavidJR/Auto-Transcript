"""On-device Chinese to Thai (or English, for Phim) subtitle translation."""

from functools import lru_cache
import re
import unicodedata

from backend.models import Segment
from backend.providers.ai.asr import MLX_THREAD, hf_snapshot, to_simplified_chinese
from backend.providers.ai.base import TranslationProvider

_MODEL = "translate-studio/Hunyuan-MT3-1.8B-8bit-MLX"
_REVISION = "30ae53d9c1c7cc157c81ce999f1e38f83dd4c285"


@lru_cache(maxsize=1)
def _load():
    try:
        from mlx_lm import load
    except ImportError as exc:
        raise RuntimeError(
            "Bộ dịch Hy-MT3 MLX chỉ chạy trên Mac Apple Silicon. "
            "Trên Windows, hãy chọn Google Translate, Google Gemini hoặc OpenAI trong Cài đặt."
        ) from exc

    folder = hf_snapshot(_MODEL, revision=_REVISION)
    return load(folder)


def _run(prompt: str) -> str:
    def run():
        # mlx_lm makes its stream at import, so import on the MLX thread too.
        from mlx_lm import generate
        from mlx_lm.sample_utils import make_sampler

        model, tokenizer = _load()
        return generate(model, tokenizer, prompt=prompt, max_tokens=256, verbose=False,
                        sampler=make_sampler(temp=0.0, top_p=0.9)).strip()

    # One worker thread also serializes calls, replacing the old lock.
    return MLX_THREAD.submit(run).result()


def _translate(text: str, lang: str = "th") -> str:
    # Tencent's documented instruction and terminology templates.
    target = {"en": "英语", "vi": "越南语"}.get(lang, "泰语")
    instruction = f"将以下文本翻译为{target}，注意只需要输出翻译后的结果，不要额外解释：\n\n{text}"
    if lang == "th":
        terms = "\n".join(f"{zh} 翻译成 {th}" for zh, th in _glossary(text).items())
        if terms:
            instruction = f"参考下面的翻译：\n{terms}\n\n{instruction}"
    # The MLX conversion ships without the base model's chat template.
    return _run(f"<｜hy_begin▁of▁sentence｜><｜hy_User｜>{instruction}<｜hy_Assistant｜>")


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


def translate_text(text: str, lang: str = "th") -> str:
    text = to_simplified_chinese(text)
    if not re.search("[一-鿿]", text):
        return text  # Nothing Chinese to translate (ASR noise like 'the。', numbers).
    if lang in ("en", "vi"):
        name = "Vietnamese" if lang == "vi" else "English"
        translated = unicodedata.normalize("NFC", " ".join(_translate(text, lang).split()))
        if not re.search("[A-Za-z]", translated) or re.search("[一-鿿\ufffd\u0E00-\u0E7F]", translated):
            raise ValueError(f"Expected {name} translation for {text!r}")
        if re.search(r"(.{1,16})\1{3,}", translated):
            raise ValueError(f"Suspect {name} translation for {text!r}")
        return translated
    translated = _culinary_phrase(text) or _translate(text)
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
    def __init__(self, lang: str = "th") -> None:
        self.lang = lang

    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            raise ValueError("No speech detected")
        return [s.model_copy(update={"th_text": translate_text(s.zh_text, self.lang)}) for s in segments]
