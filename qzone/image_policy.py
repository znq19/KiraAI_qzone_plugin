import random
from collections.abc import Callable


def draw_target(minimum: int, maximum: int, randint: Callable[[int, int], int] = random.randint) -> int:
    minimum = max(0, int(minimum))
    maximum = max(minimum, int(maximum))
    return randint(minimum, maximum)


def build_instruction(target: int, maximum: int) -> str:
    target = max(0, int(target))
    maximum = max(target, int(maximum))
    if target == 0:
        return (
            "本次随机配图目标为0：由你根据内容自主决定是否配图，可选0至"
            f"{maximum}张。"
        )
    return (
        f"本次随机配图目标为{target}张：优先从[近期图片]清单选择恰好{target}张，"
        "并用image_indices传入 qzone_publish；只有可用候选不足时才允许少图或纯文字发布。"
    )


def dedupe_sources(sources: list[str]) -> list[str]:
    return list(dict.fromkeys(source for source in sources if source))


DEFAULT_DESC_MAX_CHARS = 80


def candidate_label(description: str | None, max_chars: int = 0) -> str:
    """清单/提示词里展示的图片描述。

    max_chars > 0 时截断（默认不截断，由调用方传入配置值）——识图模型对
    「图片里有文字」会把文字全输出，截图类描述可能几百字，5 张就能上千字符，
    而这段文本每一轮都会进 prompt，所以展示层必须能截。
    """
    text = description or "图片内容暂未识别（仍可作为配图选择）"
    if max_chars and len(text) > max_chars:
        return text[: max_chars - 1] + "…"
    return text


def resolve_described_sources(
    described_sources: list[str],
    chosen_indices: list[int],
    target: int,
    maximum: int,
) -> list[str]:
    selected = dedupe_sources(
        described_sources[index - 1]
        for index in chosen_indices
        if 1 <= index <= len(described_sources)
    )
    if target > 0:
        for source in described_sources:
            if len(selected) >= target:
                break
            if source not in selected:
                selected.append(source)
        return selected[:target]
    return selected[:maximum]


def build_publish_guidance(mode: str, selfie_available: bool) -> str:
    """Describe available publishing choices without triggering a post by itself."""
    context = (
        "以下引导仅在你决定发布QQ空间或收到发布任务时适用，不要求每轮聊天发布。"
        "文案可结合当前时间、已知生活日程、或本会话近期话题，符合人设，自然分享生活，"
        "不必每次总结聊天；需要日程时可使用本轮已有工具查询，不要把未知日程当成事实。"
    )
    if mode == "selfie":
        choice = (
            "当前为自拍模式：自主发布时仅使用本次自拍生成结果配图，通过 images 传入 qzone_publish；"
            "不要使用近期聊天图片、image_indices 或 want_images，也不要先发布纯文字。"
            "用户明确要求纯文字或指定其他配图时遵从用户选择，沿用通用发布流程。"
        )
    else:
        choice = (
            "当前为混合模式：可选择近期图片配图或纯文字；"
            "近期图片用 image_indices 选择，已知图片路径或URL用 images 传入。"
        )
    if not selfie_available:
        if mode == "selfie":
            choice += (
                "本轮没有可用的自拍生成工具；自主自拍发布仅在上下文已有本次自拍任务成功返回的实际路径时继续，"
                "否则暂停自主自拍发布，不要用聊天图片或纯文字替代；用户明确指定的发布需求仍照常处理。"
            )
        return context + choice
    if mode == "mixed":
        choice += "也可自主选择生成一张符合文案的自拍。"
    return context + choice + (
        "选择自拍时先调用 generate_selfie，再将成功返回的实际图片路径放入 qzone_publish 的 images，"
        "文案放入 text，不传 image_indices 或 want_images。"
        "自拍提示使用 the character 指代角色，描述姿势、服装、环境，外貌沿用人设参考图。"
        "只使用实际返回的图片结果，不要为了凑近期图片的随机目标数量重复生成自拍。"
        "生成仍在进行时等待完成通知，收到结果后继续原来的空间发布任务，不要重复生成或提前发布；"
        "生成失败时如实处理，本次自拍发布暂停。"
        "除非有明确的聊天发送需求，生成结果只用于空间配图，不必另发到群聊或私聊。"
    )
