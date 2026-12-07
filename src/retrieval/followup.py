"""第 4 步：生成阶梯追问（L1 是什么 → L2 为什么 → L3 换成别的会怎样）。

追问素材来自 `docs/追问话术-10组.csv`（W1 手工写的 10 组话术），
按学生原问题做关键词匹配；匹配不到就退回通用模板，保证任何问题都能问。

设计约束（W3）：
- 一轮只问一句，不泄露答案；
- 答对不提前结束：L1 → L2 → L3 逐层深入，第 3 轮无论答得怎样都收敛到结论（由调用方处理）；
- 学生「部分」时补一句"差在哪"的提示再问，不换层级；
- 「偏离 / 未答」时换成更具体、更小的问法，避免越问越抽象把人问跑。
"""

import re

from retrieval.search import query_terms

# 与 docs/追问话术-10组.csv 一一对应；改话术先改 CSV，再同步这里
GROUPS = [
    {"id": 1, "topic": "整数除法丢小数", "ref": "第3章-58", "category": "因果",
     "keywords": "整数 相除 除法 小数 平均分 丢 截断",
     "raw": "为什么我算出来平均分是错的",
     "l1": "程序里 favg 声明成什么类型，nsum 又是什么类型？",
     "l2": "两个 int 相除，结果应该是什么类型？",
     "l3": "如果先把 nsum 转成 float 再除，结果会变吗？",
     "key_points": "两个整数相除结果仍是整数，小数被截掉；必须至少一个操作数是浮点型",
     "common_error": "漏掉前提（没注意变量类型）"},
    {"id": 2, "topic": "i++ 与 ++i", "ref": "第3章-17", "category": "对比",
     "keywords": "自增 自减 前置 后置 先后 赋值 i++ ++i",
     "raw": "i++ 和 ++i 是不是一回事",
     "l1": "这行 j=i++ 里，赋值和自增谁先发生？",
     "l2": "为什么 C 要规定先取旧值再自增？",
     "l3": "若 i 初始为 5，j=i++ 后 k=++i，i、j、k 各是多少？",
     "key_points": "j=i++ 取旧值后自增；k=++i 先自增再赋值；最终 j=5 k=7 i=7",
     "common_error": "概念混淆（以为两者等价）"},
    {"id": 3, "topic": "强制类型转换", "ref": "第3章-53", "category": "应用",
     "keywords": "强制 类型 转换 float 括号 取整 截断",
     "raw": "什么时候要写括号 float",
     "l1": "(float)nsum/3 和 nsum/3 哪一步先算？",
     "l2": "为什么必须先转换再除，不能除完再转？",
     "l3": "(int)3.9 的结果是 3 还是 4，为什么？",
     "key_points": "类型转换只影响当前表达式；先转换后运算才改变结果类型；取整是截断不是四舍五入",
     "common_error": "因果倒置（以为除完再转会生效）"},
    {"id": 4, "topic": "char 与 ASCII", "ref": "第3章-48", "category": "因果",
     "keywords": "字符 ASCII char 65 编码 字母",
     "raw": "字符 A 和数字 65 是什么关系",
     "l1": "'A' 存进 char 变量里实际存的是什么？",
     "l2": "为什么 'A'+1 会得到 'B'？",
     "l3": "'a'-'A' 等于多少，能拿来做什么？",
     "key_points": "char 本质是 1 字节整数，存的是 ASCII 码；字符可参与算术运算",
     "common_error": "概念混淆（以为 char 存的是图形）"},
    {"id": 5, "topic": "指针变量存什么", "ref": "第3章-66", "category": "定义",
     "keywords": "指针 地址 存放 变量 内存",
     "raw": "指针变量里到底装了什么",
     "l1": "指针变量里存的是数据本身，还是地址？",
     "l2": "为什么取值要写星号，打印地址要用百分号 p？",
     "l3": "int *p 之后直接写星号 p 等于 5 会发生什么？",
     "key_points": "指针存的是地址；星号是解引用；未指向有效内存就解引用属未定义行为",
     "common_error": "漏掉前提（没先让指针指向变量）"},
    {"id": 6, "topic": "星号的不同含义", "ref": "第3章-69", "category": "对比",
     "keywords": "星号 解引用 取地址 指针 定义 表达式",
     "raw": "两个星号是一个意思吗",
     "l1": "定义 int *p 里的星号和表达式里的星号 p 作用一样吗？",
     "l2": "编译器靠什么区分这两种星号？",
     "l3": "&a 和星号 &a 分别是什么？",
     "key_points": "定义处星号是类型说明；表达式里星号是解引用；&a 取地址、星号&a 还原为 a",
     "common_error": "概念混淆（把声明语法当运算）"},
    {"id": 7, "topic": "短路求值", "ref": "第4章-16", "category": "因果",
     "keywords": "短路 逻辑 与 或 求值 真假",
     "raw": "a 大于 0 并且 b 除以 a 大于 1 会不会崩",
     "l1": "a 等于 0 时，后面那个 b/a 还会被计算吗？",
     "l2": "为什么 C 要设计成不先算第二个？",
     "l3": "把两个与号换成一个与号，会有什么后果？",
     "key_points": "逻辑与左侧为假时右侧不求值；单个与号不做短路，会真的除以 0",
     "common_error": "因果倒置（以为两边都会算）"},
    {"id": 8, "topic": "else 的配对", "ref": "第4章-33", "category": "应用",
     "keywords": "else 配对 花括号 嵌套 if 缩进",
     "raw": "if 不写花括号 else 到底配哪个",
     "l1": "没写花括号时 else 跟哪个 if 配对？",
     "l2": "为什么缩进不能决定配对关系？",
     "l3": "想让 else 配外层 if，最小改动是什么？",
     "key_points": "else 与最近未配对 if 配对；缩进只是给人看的；加花括号改变配对",
     "common_error": "跨页遗漏（没看到配对规则页）"},
    {"id": 9, "topic": "switch 与 break", "ref": "第4章-59", "category": "因果",
     "keywords": "switch break 贯穿 case 分支",
     "raw": "switch 里不写 break 会怎样",
     "l1": "少了 break，程序执行完这个 case 之后去哪？",
     "l2": "为什么 switch 要设计成继续往下执行？",
     "l3": "什么场景反而故意不写 break？",
     "key_points": "break 跳出 switch；不写会贯穿到下一个 case；多分支共用同一段代码时可故意省略",
     "common_error": "漏掉前提（没注意贯穿是特性）"},
    {"id": 10, "topic": "do-while 与 while", "ref": "第5章-17", "category": "对比",
     "keywords": "do while do-while 循环 执行 判断 至少",
     "raw": "do while 和 while 有什么不一样",
     "l1": "do-while 和 while 各自至少执行几次循环体？",
     "l2": "为什么 do-while 的判断要写在后面？",
     "l3": "输密码直到正确为止，该用哪个，为什么？",
     "key_points": "do-while 先执行后判断至少一次；while 先判断可能一次都不执行",
     "common_error": "概念混淆（只说语序不同）"},
]

GENERIC = {
    "L1": "先别急着要答案。你能用自己的话说说「{topic}」是什么吗？",
    "L2": "那为什么是这样？试着说出背后的原因或规则。",
    "L3": "如果条件换一下，结果会变吗？举一个具体的例子。",
}

LEVELS = ("L1", "L2", "L3")
MAX_ROUNDS = 3


# 先用强特征锁定话术组（避免「小数」这种单字把 printf 题错配到整数除法组），
# 匹配不上再退回关键词打分。顺序有讲究：星号/解引用要先于「指针」判断。
PATTERNS = [
    (6, re.compile(r"星号|解引用|取地址")),
    (10, re.compile(r"do\s*-?\s*while|do\.{2,}\s*while", re.I)),
    (2, re.compile(r"自增|自减|\+\+|--")),
    (3, re.compile(r"强制|类型转换|\bfloat\b|\(int\)")),
    (4, re.compile(r"ascii|\bchar\b|字符.*\d+|\d+.*字符", re.I)),
    (7, re.compile(r"短路|逻辑与|逻辑或|&&|\|\|")),
    (8, re.compile(r"\belse\b", re.I)),
    (9, re.compile(r"\bswitch\b", re.I)),
    (5, re.compile(r"指针|内存地址|地址")),
    (1, re.compile(r"相除|除法|整数")),
]


def match_group(question: str) -> dict | None:
    """先按强特征锁定，再用关键词打分；关键词至少命中 2 个才算匹配，避免错配话术。"""
    for gid, pattern in PATTERNS:
        if pattern.search(question):
            return next(g for g in GROUPS if g["id"] == gid)

    terms = set(query_terms(question))
    best, best_score = None, 0
    for group in GROUPS:
        keyword_terms = set(query_terms(group.get("keywords", "")))
        text_terms = set(query_terms(" ".join([group["topic"], group["raw"], group["key_points"]])))
        keyword_hits = len(terms & keyword_terms)
        score = 2 * keyword_hits + len(terms & text_terms)
        if keyword_hits >= 2 and score > best_score:
            best, best_score = group, score
    return best


def next_prompt(question: str, round_no: int, diagnosis: dict | None = None) -> dict | None:
    """返回下一句追问：{level, prompt, key_points, source}；round_no 超出 3 返回 None（该收敛了）。

    diagnosis 为上一轮的诊断结果（第一轮传 None）。升降级规则见模块说明。
    """
    if round_no > MAX_ROUNDS:
        return None
    level = LEVELS[round_no - 1]
    group = match_group(question)
    if group:
        prompt = group[level.lower()]
    else:
        prompt = GENERIC[level].format(topic=question.strip().rstrip("？?。"))

    label = (diagnosis or {}).get("label")
    if label == "部分":
        # 不升级，先提醒把没说到的点补上；不把切词碎片直接甩给学生，避免出现"值后"这类怪词
        prompt = f"再想一步，把刚才没说到的那点补上。{prompt}"
    elif label in ("偏离", "未答"):
        # 换更具体的锚点，避免同一个抽象问题再问一遍
        prompt = f"把范围缩小一点：先只回答这一句——{prompt}"

    return {
        "level": level,
        "prompt": prompt,
        "key_points": (group or {}).get("key_points", ""),
        "source": "话术库" if group else "通用模板",
        "group_id": (group or {}).get("id"),
    }
