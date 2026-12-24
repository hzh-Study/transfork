# -*- coding: utf-8 -*-
"""探测：用与 run_diagnosis_task 完全相同的提示词直连真实模型，取原始输出并过校验器。

只读配置 + 一次模型调用；不创建任务、不写库。原始输出存 raw_diagnosis_output.txt。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPO = Path("C:/Users/20992/Desktop/xm/code/transfork")
sys.path.insert(0, str(REPO / "backend"))
os.environ.setdefault(
    "DATABASE_URL",
    "mysql+aiomysql://offresume:offresume@127.0.0.1:3306/offresume?charset=utf8mb4",
)
key_file = Path("C:/Users/20992/Desktop/xm/code/offresume-env/enc.key")
os.environ.setdefault("OFFRESUME_ENCRYPTION_KEY", key_file.read_text(encoding="utf-8").strip())

from app.main import DIAGNOSIS_RUBRIC, decrypt_api_key, extract_json_diagnosis  # noqa: E402
from app.main import ModelConfigRow, SessionFactory  # noqa: E402


async def main() -> None:
    # 1) 快照（本地预览端点，不调模型）
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000/api", timeout=30.0) as client:
        r = await client.get("/resume/current")
        resume = r.json()["resume"]
        r = await client.post(
            "/diagnosis-preview",
            json={"raw_revision": resume["rawRevision"], "structure_revision": resume["structureRevision"], "config_id": 1},
        )
        snapshot = r.json()["input_snapshot"]

    system_content = (
        "请只根据输入中的当前结构化简历和未识别内容进行全文诊断。"
        "不要编造事实、数字、时间、技能、经历或招聘结论。"
        "严格返回 JSON：三个固定维度 structure_completeness、quantified_content、professional_language；"
        "每个维度有 name、score、evidence[]、basis。实际缺少内容按可观察 rubric 评分；"
        "只有发送内容不足以判断时才将 score 设为 null，并在 evidence 说明信息不足。"
        "综合分为三个 score 的算术平均值；任一 score 为 null 时 overall_score 必须为 null。"
        "issues[] 按 high、medium、low 排序，每条含 location、problem、reason、suggestion。"
        "最后在 disclaimer 说明这是辅助判断、不是招聘结果预测。"
        + json.dumps({"rubric": DIAGNOSIS_RUBRIC}, ensure_ascii=False)
    )
    request_body = {
        "messages": [
            {"role": "system", "content": system_content},
            {"role": "user", "content": json.dumps(snapshot, ensure_ascii=False)},
        ],
        "stream": True,
    }

    # 2) 取配置与密钥
    async with SessionFactory() as session:
        config = await session.get(ModelConfigRow, 1)
        api_key = decrypt_api_key(config.api_key_ciphertext)
        model_name = config.model_name
        base_url = config.base_url

    # 3) 直连模型（与应用同参）
    request_body["model"] = model_name
    parts: list[str] = []
    completed = False
    async with httpx.AsyncClient(timeout=120.0) as client:
        async with client.stream(
            "POST",
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=request_body,
        ) as resp:
            print(f"HTTP {resp.status_code}")
            if resp.is_error:
                body = await resp.aread()
                print(f"错误响应: {body[:500]!r}")
                return
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    completed = True
                    break
                chunk = json.loads(data)
                delta = (((chunk.get("choices") or [{}])[0]).get("delta") or {}).get("content")
                if isinstance(delta, str):
                    parts.append(delta)

    content = "".join(parts)
    out_path = Path("C:/Users/20992/Desktop/xm/code/offresume-impl-notes/raw_diagnosis_output.txt")
    out_path.write_text(content, encoding="utf-8")
    print(f"completed=[DONE]={completed} 长度={len(content)} 已存 {out_path}")
    print(f"开头200字: {content[:200]!r}")
    print(f"结尾200字: {content[-200:]!r}")

    # 4) 过应用同款校验器
    try:
        result = extract_json_diagnosis(content)
        print("extract_json_diagnosis: 通过 ✓")
        print(json.dumps({k: (v if k != 'issues' else f'{len(v)}条') for k, v in result.items()}, ensure_ascii=False)[:400])
    except Exception as error:  # noqa: BLE001
        print(f"extract_json_diagnosis: 失败 ✗ {type(error).__name__}: {error}")
        # 附注：手工定位 JSON 起止，帮助判断是否围栏/散文问题
        first_brace = content.find("{")
        last_brace = content.rfind("}")
        print(f"首个 {{ 位置={first_brace} 最后 }} 位置={last_brace} 总长={len(content)}")
        if first_brace >= 0 and last_brace > first_brace:
            try:
                probe = json.loads(content[first_brace : last_brace + 1])
                print("但截取 {{...}} 后 json.loads 成功 —— 问题在围栏/散文包裹")
                dims = probe.get("dimensions") or []
                scores = [d.get("score") for d in dims if isinstance(d, dict) and d.get("score") is not None]
                if len(scores) == 3:
                    mean = sum(scores) / 3
                    print(f"scores={scores} 均值={mean!r} overall={probe.get('overall_score')!r} 差={abs(float(probe.get('overall_score') or -1) - mean)!r}")
            except Exception as inner:  # noqa: BLE001
                print(f"截取后仍解析失败: {inner}")
                # 逐维度键与 issues 键检查
                try:
                    probe = json.loads(content[first_brace : last_brace + 1])
                except Exception:
                    probe = None
                if isinstance(probe, dict):
                    print(f"顶层键: {list(probe)}")


if __name__ == "__main__":
    asyncio.run(main())
