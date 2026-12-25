"""
OneBot v11 WebSocket 客户端
- 连接 NapCat (默认 ws://localhost:3001)
- 异步心跳监测与断线自动重连
- 统一 API 调用（send_private_msg, send_group_msg 等）
"""

import json
import asyncio
import time
import logging
from typing import Any, Callable, Coroutine, Dict, Optional
import websockets
from config import config
from onebot.cq_code import cq_util

logger = logging.getLogger("chatbot.onebot_client")


class OneBotClient:
    """OneBot 协议端客户端"""

    def __init__(self):
        self.ws: Optional[websockets.WebSocketClientProtocol] = None
        self.connected = False
        self.self_id: int = 0
        self._pending_requests: Dict[str, asyncio.Future] = {}
        self._event_handler: Optional[Callable[[Dict[str, Any]], Coroutine]] = None

    def set_event_handler(self, handler: Callable[[Dict[str, Any]], Coroutine]):
        self._event_handler = handler

    async def connect_loop(self):
        """长轮询连接主循环"""
        ws_url = config.get("bot", "ws_url") or "ws://localhost:3001"
        logger.info(f"正在连接 NapCat OneBot v11: {ws_url}")

        while True:
            try:
                async with websockets.connect(ws_url, ping_interval=20, ping_timeout=20) as ws:
                    self.ws = ws
                    self.connected = True
                    logger.info("✅ 成功连接到 NapCat (OneBot v11)！")

                    # 主动获取当前登录 QQ 账号
                    login_res = await self.call_action("get_login_info", {})
                    uid = login_res.get("data", {}).get("user_id")
                    if uid:
                        self.self_id = int(uid)
                        logger.info(f"🤖 机器人 QQ 账号已就绪: {self.self_id}")

                    async for raw in ws:
                        try:
                            data = json.loads(raw)
                            # 如果事件包含 self_id 且本地尚未记录，自动记录
                            if data.get("self_id") and not self.self_id:
                                self.self_id = int(data["self_id"])

                            # 1. API 响应包唤醒
                            echo = data.get("echo")
                            if echo:
                                if "get_login_info" in str(echo):
                                    ret_uid = data.get("data", {}).get("user_id")
                                    if ret_uid:
                                        self.self_id = int(ret_uid)
                                        logger.info(f"🤖 机器人 QQ 账号已就绪: {self.self_id}")
                                if echo in self._pending_requests:
                                    fut = self._pending_requests.pop(echo)
                                    if not fut.done():
                                        fut.set_result(data)
                                continue

                            # 2. 正常事件分发
                            if self._event_handler:
                                asyncio.create_task(self._event_handler(data))

                        except json.JSONDecodeError:
                            pass
                        except Exception as e:
                            logger.error(f"处理 OneBot 原始事件异常: {e}", exc_info=True)

            except (websockets.ConnectionClosed, ConnectionRefusedError, OSError) as e:
                self.connected = False
                self.ws = None
                logger.warning(f"NapCat 连接中断 ({e})，将在 5 秒后尝试重连…")
                await asyncio.sleep(5)

    async def call_action(self, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """调用 OneBot API 动作"""
        if not self.ws or not self.connected:
            logger.warning(f"无法调用 {action}：NapCat 尚未连接")
            return {"status": "failed", "retcode": -1, "message": "not connected"}

        echo = f"req_{int(time.time() * 1000)}_{action}"
        payload = {"action": action, "params": params, "echo": echo}

        fut = asyncio.get_running_loop().create_future()
        self._pending_requests[echo] = fut

        try:
            await self.ws.send(json.dumps(payload))
            return await asyncio.wait_for(fut, timeout=10.0)
        except asyncio.TimeoutError:
            self._pending_requests.pop(echo, None)
            return {"status": "failed", "retcode": -2, "message": "timeout"}
        except Exception as e:
            self._pending_requests.pop(echo, None)
            return {"status": "failed", "retcode": -3, "message": str(e)}

    async def send_private_msg(self, user_id: int, message: str, emoji_path: Optional[str] = None):
        """发送私聊消息（可选附加表情包）"""
        full_msg = message
        if emoji_path:
            full_msg = f"{full_msg}\n{cq_util.image(emoji_path)}" if full_msg else cq_util.image(emoji_path)

        await self.call_action("send_private_msg", {"user_id": user_id, "message": full_msg})

    async def send_group_msg(self, group_id: int, message: str, emoji_path: Optional[str] = None, at_qq: Optional[int] = None):
        """发送群聊消息（可选 @ 提问者与附加表情包）"""
        full_msg = message
        if at_qq:
            full_msg = f"{cq_util.at(at_qq)} {full_msg}"
        if emoji_path:
            full_msg = f"{full_msg}\n{cq_util.image(emoji_path)}" if full_msg else cq_util.image(emoji_path)

        await self.call_action("send_group_msg", {"group_id": group_id, "message": full_msg})


onebot_client = OneBotClient()
