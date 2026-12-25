"""
核心数据结构定义
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class MessageSegment:
    type: str  # text, image, at, reply, face
    data: Dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.data.get("text", "") if self.type == "text" else ""

    @property
    def image_url(self) -> str:
        return self.data.get("url", "") or self.data.get("file", "") if self.type == "image" else ""


QQ_FACE_MAP: Dict[str, str] = {
    "0": "惊讶", "1": "撇嘴", "2": "色", "3": "发呆", "4": "得意", "5": "流泪", "6": "害羞",
    "7": "闭嘴", "8": "睡", "9": "大哭", "10": "尴尬", "11": "发怒", "12": "调皮", "13": "呲牙",
    "14": "微笑", "15": "难过", "16": "酷", "17": "抓狂", "18": "吐", "19": "偷笑", "20": "可爱",
    "21": "白眼", "22": "傲慢", "23": "饥饿", "24": "困", "25": "惊恐", "26": "流汗", "27": "憨笑",
    "28": "悠闲", "29": "奋斗", "30": "咒骂", "31": "疑问", "32": "嘘", "33": "晕", "34": "折磨",
    "35": "衰", "36": "骷髅", "37": "敲打", "38": "再见", "39": "擦汗", "40": "抠鼻", "41": "鼓掌",
    "42": "糗大了", "43": "坏笑", "44": "左哼哼", "45": "右哼哼", "46": "哈欠", "47": "鄙视",
    "48": "委屈", "49": "快哭了", "50": "阴险", "51": "亲亲", "52": "吓", "53": "可怜",
    "54": "菜刀", "55": "西瓜", "56": "啤酒", "57": "篮球", "58": "乒乓", "59": "咖啡",
    "60": "饭", "61": "猪头", "62": "玫瑰", "63": "凋谢", "64": "示爱", "65": "爱心",
    "66": "心碎", "67": "蛋糕", "68": "闪电", "69": "炸弹", "70": "刀", "71": "足球",
    "72": "瓢虫", "73": "便便", "74": "月亮", "75": "太阳", "76": "礼物", "77": "拥抱",
    "78": "强", "79": "弱", "80": "握手", "81": "胜利", "82": "抱拳", "83": "勾引",
    "84": "拳头", "85": "差劲", "86": "爱你", "87": "NO", "88": "OK", "89": "爱情",
    "90": "飞吻", "91": "跳跳", "92": "发抖", "93": "怄火", "94": "转圈", "95": "磕头",
    "96": "回头", "97": "跳绳", "98": "挥手", "99": "激动", "100": "街舞", "101": "献吻",
    "102": "左太极", "103": "右太极", "172": "幽灵", "173": "冷汗", "174": "打脸", "175": "托腮",
    "176": "叹气", "177": "脑呆", "178": "无语", "179": "辣眼睛", "180": "滑稽", "181": "doge",
    "182": "惊喜", "183": "踩", "184": "包汪", "212": "小八", "240": "无聊", "260": "打call",
    "261": "变形", "262": "变形笑", "263": "变形哭", "264": "真棒", "265": "脸红", "266": "巨汗",
    "267": "大笑", "268": "笑哭", "269": "翻白眼", "270": "捂脸", "271": "奸笑", "272": "机智",
    "273": "皱眉", "274": "耶", "275": "吃瓜", "276": "加油", "277": "汗", "278": "笑哭",
    "279": "加油鸭", "280": "面壁", "281": "暗中观察", "282": "问号脸", "283": "叹气",
    "284": "狂笑", "285": "拜托", "286": "幽灵", "287": "给力", "288": "赞",
    "297": "打脸", "298": "头秃", "299": "问号", "300": "酸了", "301": "绝望", "302": "好嗨哟",
    "303": "惊呆", "304": "无眼看", "305": "沧桑", "306": "生病", "307": "击掌", "308": "无所谓",
    "314": "摸鱼", "315": "牛", "318": "干杯", "320": "苦涩", "324": "我没事"
}


@dataclass
class OneBotMessageEvent:
    time: int
    self_id: int
    post_type: str  # message, notice, request, meta_event
    message_type: str  # private, group
    sub_type: str
    message_id: int
    user_id: int
    message: List[MessageSegment]
    raw_message: str
    font: int = 0
    sender: Dict[str, Any] = field(default_factory=dict)
    group_id: Optional[int] = None
    target_id: Optional[int] = None

    @property
    def is_private(self) -> bool:
        return self.message_type == "private"

    @property
    def is_group(self) -> bool:
        return self.message_type == "group"

    @property
    def sender_name(self) -> str:
        if self.is_group:
            return self.sender.get("card") or self.sender.get("nickname") or str(self.user_id)
        return self.sender.get("nickname") or str(self.user_id)

    @property
    def text_content(self) -> str:
        parts = []
        for s in self.message:
            if s.type == "text":
                parts.append(s.text)
            elif s.type == "face":
                fid = str(s.data.get("id", ""))
                fname = QQ_FACE_MAP.get(fid, f"表情#{fid}")
                parts.append(f"[{fname}]")
            elif s.type == "marketface":
                mname = s.data.get("name") or "表情包"
                parts.append(f"[{mname}]")
        return "".join(parts).strip()

    @property
    def image_urls(self) -> List[str]:
        return [s.image_url for s in self.message if s.type == "image" and s.image_url]

    @property
    def session_id(self) -> str:
        if self.is_group and self.group_id:
            return f"group_{self.group_id}"
        return f"private_{self.user_id}"


class MoodState(dict):
    """七维情绪状态对象（同时支持属性访问与字典键值访问）"""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        defaults = {
            "happy": 50.0,
            "wronged": 10.0,
            "tsundere": 30.0,
            "lazy": 40.0,
            "touched": 20.0,
            "shy": 15.0,
            "alert": 10.0,
            "step_limit": 20.0,
            "deadband": 3.0,
            "extreme_damping": 0.6,
            "overnight_decay": 0.25,
            "joy": 0.5,
            "anger": 0.0,
            "sorrow": 0.0,
            "fear": 0.0,
            "love": 0.5,
            "disgust": 0.0,
            "calm": 0.8,
        }
        for k, v in defaults.items():
            if k not in self:
                self[k] = v

    def __getattr__(self, name: str) -> Any:
        if name in self:
            return self[name]
        # 向后兼容属性映射
        if name == "joy":
            return float(self.get("happy", 50.0)) / 100.0
        if name == "anger":
            return float(self.get("tsundere", 30.0)) / 100.0
        if name == "sorrow":
            return float(self.get("wronged", 10.0)) / 100.0
        if name == "love":
            return float(self.get("touched", 20.0)) / 100.0
        if name == "calm":
            return float(self.get("lazy", 40.0)) / 100.0
        raise AttributeError(f"'MoodState' object has no attribute '{name}'")

    def __setattr__(self, name: str, value: Any):
        self[name] = value

    def to_dict(self) -> Dict[str, Any]:
        return dict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MoodState":
        return cls(data or {})
