"""Publishing choices, capability guidance, and isolation from recent-image fillers."""

import time

import _bootstrap as B

SID = "qq:gm:123"
SELFIE = "data/temp/selfie.jpg"


class ToolSet:
    """Mirror the request-local ToolSet operations used by the plugin."""

    def __init__(self, *names):
        self.tools = {
            name: B._Simple(name=name, description="现有发布说明") for name in names
        }

    def get(self, name):
        return self.tools.get(name)

    def add(self, tool):
        self.tools[tool.name] = tool


def event(scheduled=False, target=3, maximum=3, text=None, notice=False):
    messages = []
    if scheduled:
        messages.append(
            B.KiraIMMessage(
                extra={
                    "qzone_publish_task": True,
                    "qzone_target_image_count": target,
                    "qzone_max_image_count": maximum,
                }
            )
        )
    if text is not None:
        messages.append(
            B.KiraIMMessage(
                extra={},
                chain=[B.Text(text)],
                is_notice=notice,
                message_id="system_message" if notice else "user_message",
                sender=None,
            )
        )
    return B.KiraMessageBatchEvent(sid=SID, messages=messages, session=None)


class PublishModesCase(B.LoopTestCase):
    def setup_mode(self, mode, **config):
        self.plugin, self.ctx = B.make_plugin({"publish_image_mode": mode, **config})
        self.published = []

        async def noop():
            return None

        async def publish(text, images, allow_image_drop=False):
            self.published.append((text, list(images), allow_image_drop))
            return "说说发布成功"

        self.plugin._ensure_api = noop
        self.plugin._publish = publish
        self.plugin._image_registry[SID] = [
            {
                "source": "url",
                "url": "https://cdn.qq.com/recent.jpg",
                "sender": "A",
                "desc": "近期聊天图",
                "time": int(time.time()),
            }
        ]

    def guidance(self, *names):
        req = B.LLMRequest()
        req.tool_set = ToolSet(*names)
        self.run_(
            self.plugin._inject_publish_guidance(
                event(text="发条QQ空间说说"), req, None
            )
        )
        return req

    async def reject_recent_fetch(self, *args, **kwargs):
        raise AssertionError("Explicit image results must not fetch recent pictures")


class TestPublishModeGuidance(PublishModesCase):
    def test_missing_and_invalid_config_keep_recent_default(self):
        for config in ({}, {"publish_image_mode": None}, {"publish_image_mode": "bad"}):
            plugin, _ = B.make_plugin(config)
            self.assertEqual(plugin.publish_image_mode, "recent")

    def test_recent_does_not_change_prompt_or_tool(self):
        self.setup_mode("recent")
        req = self.guidance("qzone_publish", "generate_selfie")
        self.assertEqual(req.system_prompt, [])
        self.assertEqual(req.tool_set.get("qzone_publish").description, "现有发布说明")

    def test_mixed_offers_both_with_daily_context(self):
        self.setup_mode("mixed")
        req = self.guidance("qzone_publish", "generate_selfie")
        text = req.system_prompt[0].text
        for word in (
            "generate_selfie",
            "image_indices",
            "images",
            "生活日程",
            "本会话",
            "完成通知",
        ):
            self.assertIn(word, text)
        self.assertFalse(req.system_prompt[0].persist)
        self.assertIn("generate_selfie", req.tool_set.get("qzone_publish").description)

    def test_mixed_does_not_offer_unavailable_tool(self):
        self.setup_mode("mixed")
        req = self.guidance("qzone_publish")
        self.assertNotIn("generate_selfie", req.system_prompt[0].text)
        self.assertNotIn(
            "generate_selfie", req.tool_set.get("qzone_publish").description
        )

    def test_no_publish_tool_means_no_guidance(self):
        self.setup_mode("selfie")
        self.assertEqual(self.guidance("generate_selfie").system_prompt, [])
        req = B.LLMRequest()
        self.run_(self.plugin._inject_publish_guidance(event(), req, None))
        self.assertEqual(req.system_prompt, [])

    def test_selfie_missing_tool_pauses_but_can_continue_existing_result(self):
        self.setup_mode("selfie")
        text = self.guidance("qzone_publish").system_prompt[0].text
        self.assertIn("没有可用的自拍生成工具", text)
        self.assertIn("本次自拍任务成功返回", text)
        self.assertIn("暂停自主自拍发布", text)
        self.assertIn("用户明确指定的发布需求仍照常处理", text)

    def test_registered_tool_is_not_mutated_between_requests(self):
        self.setup_mode("selfie")
        shared = B._Simple(name="qzone_publish", description="原始说明")
        req = B.LLMRequest()
        req.tool_set = ToolSet("generate_selfie")
        req.tool_set.add(shared)
        self.run_(self.plugin._inject_publish_guidance(event(), req, None))
        self.assertEqual(shared.description, "原始说明")
        self.assertIsNot(req.tool_set.get("qzone_publish"), shared)
        self.assertIn("本次自拍", req.tool_set.get("qzone_publish").description)

    def test_selfie_never_injects_recent_manifest(self):
        self.setup_mode("selfie")
        req = B.LLMRequest()
        self.run_(self.plugin._inject_image_manifest(event(True), req, None))
        self.assertEqual(req.user_prompt, [])

    def test_plain_chat_keeps_mode_guidance_available(self):
        for mode in ("mixed", "selfie"):
            self.setup_mode(mode)
            req = B.LLMRequest()
            req.tool_set = ToolSet("qzone_publish", "generate_selfie")
            self.run_(
                self.plugin._inject_publish_guidance(
                    event(text="今天吃什么？"), req, None
                )
            )
            self.assertEqual(len(req.system_prompt), 1)
            self.assertIn("不要求每轮聊天发布", req.system_prompt[0].text)
            self.assertIn(
                "generate_selfie", req.tool_set.get("qzone_publish").description
            )

    def test_scheduled_task_keeps_single_guidance(self):
        self.setup_mode("mixed")
        req = B.LLMRequest()
        req.tool_set = ToolSet("qzone_publish", "generate_selfie")
        self.run_(self.plugin._inject_publish_guidance(event(True), req, None))
        self.assertEqual(len(req.system_prompt), 1)

    def test_message_content_does_not_change_guidance(self):
        for mode in ("mixed", "selfie"):
            self.setup_mode(mode)
            prompts = []
            for text, notice in (
                ("今天吃什么？", False),
                ("存储空间不足，空间站还有空间", False),
                ("发条自拍说说", False),
                ("generate_selfie: image_paths: data/temp/result.jpg", False),
                ("generate_selfie: image_paths: data/temp/result.jpg", True),
            ):
                req = B.LLMRequest()
                req.tool_set = ToolSet("qzone_publish", "generate_selfie")
                self.run_(
                    self.plugin._inject_publish_guidance(
                        event(text=text, notice=notice), req, None
                    )
                )
                self.assertEqual(len(req.system_prompt), 1)
                prompts.append(req.system_prompt[0].text)
            self.assertTrue(all(text == prompts[0] for text in prompts))
            self.assertIn("普通自拍请求或生成完成通知本身不代表要发布空间", prompts[0])

    def test_mixed_keeps_current_session_manifest(self):
        self.setup_mode("mixed")
        self.plugin._image_registry["qq:gm:other"] = [
            {
                "source": "url",
                "url": "https://cdn.qq.com/other.jpg",
                "sender": "B",
                "desc": "别的会话图片",
                "time": int(time.time()),
            }
        ]
        req = B.LLMRequest()
        self.run_(self.plugin._inject_image_manifest(event(True), req, None))
        self.assertIn("近期聊天图", req.user_prompt[0].text)
        self.assertNotIn("别的会话图片", req.user_prompt[0].text)


class TestPublishModeFlow(PublishModesCase):
    def test_selfie_allows_text_without_automatic_attachments(self):
        self.setup_mode("selfie", auto_attach_recent_image=True)
        self.plugin._fetch_recent_images_for_event = self.reject_recent_fetch
        self.plugin._fill_scheduled_publish_sources = self.reject_recent_fetch
        for scheduled in (False, True):
            text = self.run_(
                self.plugin.tool_publish(event(scheduled), text="纯文字日常")
            )
            self.assertIn("成功", text)
            self.assertEqual(self.published[-1], ("纯文字日常", [], False))

    def test_selfie_explicit_indices_use_general_publishing_flow(self):
        self.setup_mode("selfie")
        text = self.run_(
            self.plugin.tool_publish(
                event(), text="用户指定配图", images=[SELFIE], image_indices=[1]
            )
        )
        self.assertIn("成功", text)
        self.assertEqual(
            self.published[-1][1], [SELFIE, "https://cdn.qq.com/recent.jpg"]
        )

    def test_selfie_manifest_request_uses_general_publishing_flow(self):
        self.setup_mode("selfie")
        text = self.run_(
            self.plugin.tool_publish(event(), text="查看配图", want_images=True)
        )
        self.assertIn("当前可用的图片清单", text)
        self.assertEqual(self.published, [])

    def test_selfie_recovered_invalid_index_does_not_block_valid_image(self):
        self.setup_mode("selfie")
        for scheduled in (False, True):
            text = self.run_(
                self.plugin.tool_publish(
                    event(scheduled),
                    text="今日自拍\n<image_indices>[999]</image_indices>",
                    images=[SELFIE],
                )
            )
            self.assertIn("成功", text)
            self.assertEqual(self.published[-1], ("今日自拍", [SELFIE], False))

    def test_selfie_only_preserves_actual_images_despite_scheduled_count(self):
        self.setup_mode("selfie", auto_attach_recent_image=True)
        self.plugin._fetch_recent_images_for_event = self.reject_recent_fetch
        self.plugin._fill_scheduled_publish_sources = self.reject_recent_fetch
        for scheduled, target, maximum in ((True, 3, 3), (True, 0, 0), (False, 3, 3)):
            text = self.run_(
                self.plugin.tool_publish(
                    event(scheduled, target, maximum),
                    text="今天的日常",
                    images=[SELFIE],
                )
            )
            self.assertIn("成功", text)
            self.assertEqual(self.published[-1], ("今天的日常", [SELFIE], False))

    def test_selfie_rejects_invalid_sources(self):
        self.setup_mode("selfie")
        for kwargs in ({"images": ["http://127.0.0.1/x.jpg"]}, {"images": [" ", None]}):
            self.run_(self.plugin.tool_publish(event(True), text="日常", **kwargs))
        self.assertEqual(self.published, [])

    def test_mixed_explicit_images_skip_recent_fill_and_text_fallback(self):
        self.setup_mode("mixed")
        self.plugin._fetch_recent_images_for_event = self.reject_recent_fetch
        self.plugin._fill_scheduled_publish_sources = self.reject_recent_fetch
        self.run_(self.plugin.tool_publish(event(True), text="自拍", images=[SELFIE]))
        self.assertEqual(self.published, [("自拍", [SELFIE], False)])

    def test_mixed_recent_selection_still_fills_target(self):
        self.setup_mode("mixed")
        fills = []

        async def fill(sid, selected, target):
            fills.append((sid, list(selected), target))
            return selected + ["https://cdn.qq.com/fill.jpg"]

        self.plugin._fill_scheduled_publish_sources = fill
        self.run_(
            self.plugin.tool_publish(
                event(True, target=2), text="选近期图", image_indices=[1]
            )
        )
        self.assertEqual(len(fills), 1)
        self.assertEqual(len(self.published[0][1]), 2)
        self.assertTrue(self.published[0][2])

    def test_mixed_still_allows_plain_text(self):
        self.setup_mode("mixed")
        self.run_(self.plugin.tool_publish(event(), text="文字日常"))
        self.assertEqual(self.published, [("文字日常", [], False)])

    def test_image_failure_does_not_retry_as_text(self):
        self.setup_mode("selfie")
        attempts = []

        async def fail(text, images, allow_image_drop=False):
            attempts.append((list(images), allow_image_drop))
            raise RuntimeError("自拍图片读取失败")

        self.plugin._publish = fail
        text = self.run_(
            self.plugin.tool_publish(event(True), text="自拍", images=[SELFIE])
        )
        self.assertIn("自拍图片读取失败", text)
        self.assertEqual(attempts, [([SELFIE], False)])


class TestPublishModePermissions(PublishModesCase):
    def setup_permissions(self):
        self.setup_mode("selfie", master_check_enabled=True, master_ids="owner")

    def publish_from(self, sender_id, notice, message_id, sid=SID):
        incoming = B.KiraMessageBatchEvent(
            sid=sid,
            session=None,
            messages=[
                B.KiraIMMessage(
                    sender=B.User(user_id=sender_id),
                    is_notice=notice,
                    message_id=message_id,
                    chain=[B.Text("generate_selfie: image_paths: " + SELFIE)],
                    extra={},
                )
            ],
        )
        return self.run_(
            self.plugin.tool_publish(incoming, text="自拍完成后续发", images=[SELFIE])
        )

    def test_group_internal_completion_can_publish_with_master_check(self):
        self.setup_permissions()
        text = self.publish_from("unknown", True, "system_message")
        self.assertIn("成功", text)
        self.assertEqual(self.published[-1][1], [SELFIE])

    def test_private_internal_completion_can_publish_with_non_owner_sender(self):
        self.setup_permissions()
        text = self.publish_from("123", True, "system_message", sid="qq:dm:123")
        self.assertIn("成功", text)
        self.assertEqual(self.published[-1][1], [SELFIE])

    def test_non_owner_regular_message_still_rejected(self):
        self.setup_permissions()
        text = self.publish_from("123", False, "normal_message")
        self.assertIn("只有主人", text)
        self.assertEqual(self.published, [])

    def test_both_internal_notice_markers_are_required(self):
        self.setup_permissions()
        for notice, message_id in (
            (False, "system_message"),
            (True, "normal_message"),
            (False, "normal_message"),
        ):
            text = self.publish_from("unknown", notice, message_id)
            self.assertIn("只有主人", text)
        self.assertEqual(self.published, [])

    def test_owner_regular_message_still_allowed(self):
        self.setup_permissions()
        text = self.publish_from("owner", False, "normal_message")
        self.assertIn("成功", text)

    def test_scheduled_system_sender_still_allowed(self):
        self.setup_permissions()
        text = self.publish_from("system_qzone_task", True, "system_message")
        self.assertIn("成功", text)


class TestPublishModeSchedule(PublishModesCase):
    def capture_task(self, mode):
        self.setup_mode(mode)
        self.plugin.task_group_ids = ["123"]
        self.plugin._is_in_blackout = lambda: False
        self.instructions = []

        async def send(text, **kwargs):
            self.instructions.append((text, kwargs))
            return True

        self.plugin._send_task_instruction = send
        self.plugin._draw_auto_publish_image_target = lambda: 3
        self.run_(self.plugin._auto_publish_job())
        return self.instructions[0][0]

    def test_selfie_instruction_does_not_demand_recent_images(self):
        text = self.capture_task("selfie")
        self.assertIn("生活日程", text)
        self.assertIn("自拍生成结果", text)
        self.assertIn("完成通知", text)
        self.assertNotIn("image_indices", text)
        self.assertNotIn("恰好3张", text)

    def test_mixed_instruction_keeps_both_branches(self):
        text = self.capture_task("mixed")
        self.assertIn("自拍", text)
        self.assertIn("仅针对近期图片", text)
        self.assertIn("image_indices", text)
        self.assertIn("恰好3张", text)

    def test_recent_instruction_keeps_existing_flow(self):
        text = self.capture_task("recent")
        self.assertNotIn("自拍", text)
        self.assertIn("恰好3张", text)
        self.assertIn("聊天记录里见过", text)

    def test_selfie_direct_background_is_skipped_without_api_or_model_call(self):
        self.setup_mode("selfie")

        async def reject(*args, **kwargs):
            raise AssertionError("Unsupported selfie backend must not run")

        self.plugin._ensure_api = reject
        self.plugin._legacy_auto_publish = reject
        self.run_(self.plugin._auto_publish_job())
        self.assertIsNone(self.plugin.last_auto_publish_time)
        self.assertEqual(self.published, [])

    def test_selfie_task_does_not_prefetch_recent_images(self):
        self.setup_mode("selfie")
        self.plugin.task_group_ids = ["123"]
        self.ctx.message_processor = B._Simple(handle_im_message=self.accept_event)
        fetched = []

        async def fetch(*args, **kwargs):
            fetched.append(args)
            return []

        self.plugin._fetch_history_messages = fetch
        self.run_(self.plugin._send_task_instruction("自拍任务", with_place=True))
        self.assertEqual(self.accepted.message.extra["qzone_task"], True)
        self.assertEqual(fetched, [])

    async def accept_event(self, incoming):
        self.accepted = incoming
