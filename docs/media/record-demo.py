#!/usr/bin/env python3
"""Capture real keyless MCP output; replay it as terminal frames (no chat UI claim)."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NOTICE = "실제 사람 0명, 여론 아님"


async def capture():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    # Only dependency lookup and temporary state survive; no user keys or config.
    with tempfile.TemporaryDirectory(prefix="policy-preview-demo-") as temporary:
        env = {"PATH": os.environ.get("PATH", ""), "HOME": temporary,
               "PYTHONPATH": str(ROOT / "engine"), "PYTHONUTF8": "1",
               "PP_DATA_DIR": temporary, "PP_PANEL_BUNDLE": temporary + "/absent.gz",
               "PP_PERSONA_DB": temporary + "/absent.db"}
        server = ("import sys\n"
                  "def audit(event, args):\n"
                  "    if event == 'socket.connect': raise RuntimeError('offline demo')\n"
                  "sys.addaudithook(audit)\nfrom pp.mcp import main\nmain()\n")
        params = StdioServerParameters(command=sys.executable, args=["-c", server], env=env)
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                trial = await session.call_tool("try_example", {"example": "subway-free-ride"})
                assert not trial.isError
                data = trial.structuredContent
                full = await session.call_tool("get_run", {"id": data["id"], "view": "full"})
                sliced = await session.call_tool("slice_results", {
                    "id": data["id"], "filters": {"age_band": "60대"}})
                assert not full.isError and not sliced.isError
                assert data["mode"] == "archived"
                assert sliced.structuredContent["model_calls"] == 0
                assert sliced.structuredContent["cost_usd"] == 0
                overall = full.structuredContent["result"]["overall"]
                captured = {"example": "subway-free-ride", "mode": data["mode"],
                            "cards": [{key: card[key] for key in (
                                "groups", "why_ask", "questions", "contact_hints")}
                                for card in data["summary"]["cards"]],
                            "overall": {key: overall[key] for key in ("n", "rates", "variability")},
                            "attribution": full.structuredContent["result"]["attribution"],
                            "slice_text": sliced.content[0].text,
                            "model_calls": sliced.structuredContent["model_calls"],
                            "cost_usd": sliced.structuredContent["cost_usd"]}
    (HERE / "demo-output.json").write_text(
        json.dumps(captured, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return captured


def screens(data):
    card = data["cards"][0]
    first = ["먼저 만날 사람·질문",
             "공개 예시 · 보관 결과 / 지금 새로 분석한 결과 아님", "",
             "대상: " + " · ".join(card["groups"]),
             "확인할 이유: " + card["why_ask"], "",
             *["먼저 물을 질문(편집 초안): " + q for q in card["questions"]], "",
             *["찾아갈 곳(협조 여부 미확인): " + h for h in card["contact_hints"]]]
    overall = data["overall"]
    rates = overall["rates"]
    second = ["무료 예시 보여 줘 → try_example", "공개 예시 · 보관 결과", "",
              f"AI가 합성 인물 {overall['n']:,}명의 반응을 추정 · {NOTICE}",
              f"찬성 쪽 {rates['support']:.0%} · 반대 쪽 {rates['oppose']:.0%} · 모름 {rates['unknown']:.0%} · {NOTICE}",
              "", "흔들림 폭 미측정: 집단 차이를 강조하지 않음",
              "실제 조사나 공청회를 대신하지 않습니다.", "열람 비용 0원 · 새 모델 호출 0회"]
    third = ["60대만 보면? → slice_results(age_band=60대)", "공개 보관 결과를 다시 집계 · 새 분석 아님", ""]
    # The text comes directly from the real MCP response; append the adjacent notice.
    for line in data["slice_text"].splitlines():
        if any(s in line for s in ("[대표 패널]", "흔들림", "기록", "차이", "0원", "보관")):
            third.append(line + (" · " + NOTICE if "%" in line or "명" in line else ""))
    third += ["", "재집계 비용 0원 · 모델 호출 0회"]
    return [first, second, third]


def render(data, font_path):
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype(font_path, 26)
    small = ImageFont.truetype(font_path, 22)
    credit = ImageFont.truetype(font_path, 18)
    width, height = 1280, 720

    def wrap(draw, line):
        result, current = [], ""
        for char in line:
            if draw.textlength(current + char, font=font) > width - 104:
                result.append(current)
                current = "  " + char
            else:
                current += char
        return result + [current]

    with tempfile.TemporaryDirectory(prefix="policy-preview-frames-") as tmp:
        for index, lines in enumerate(screens(data)):
            frame = Image.new("RGB", (width, height), "#101820")
            draw = ImageDraw.Draw(frame)
            draw.rounded_rectangle((24, 22, 1256, 696), radius=16, fill="#17232d")
            draw.text((48, 40), "백번 미리 묻다 / MCP stdio 출력 재생", font=small, fill="#a8bdce")
            draw.text((48, 82), NOTICE, font=font, fill="#ffd795")
            y = 145
            for line in lines:
                for piece in wrap(draw, line):
                    if y > 600:
                        raise ValueError("Frame text overflow; shorten excerpt explicitly")
                    draw.text((48, y), piece, font=font, fill="#f0f5f8")
                    y += 35
            draw.text((48, 642), "키 없음 · 네트워크 연결 차단 · 실제 MCP 응답 발췌", font=small, fill="#a8bdce")
            draw.text((48, 674), "자료: NVIDIA Nemotron-Personas-Korea (CC BY 4.0), 이 프로젝트가 가공 · 상세 출처: demo-output.json", font=credit, fill="#a8bdce")
            frame.save(Path(tmp) / f"frame-{index:02}.png")
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-framerate", "1/10", "-i", str(Path(tmp) / "frame-%02d.png"),
                        "-t", "30", "-r", "24", "-c:v", "libx264", "-crf", "23",
                        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                        str(HERE / "free-example.mp4")], check=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-framerate", "1/10", "-i", str(Path(tmp) / "frame-%02d.png"),
                        "-filter_complex", "[0:v]split[a][b];[a]palettegen[p];[b][p]paletteuse",
                        "-loop", "0", str(HERE / "free-example.gif")], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("capture", "show", "render"))
    parser.add_argument("--font", help="Path to an installed Korean TrueType/OpenType font")
    args = parser.parse_args()
    data = asyncio.run(capture()) if args.mode == "capture" else json.loads(
        (HERE / "demo-output.json").read_text(encoding="utf-8"))
    if args.mode == "render":
        if not args.font:
            parser.error("render requires --font (Korean font)")
        render(data, args.font)
    else:
        for screen in screens(data):
            print("\n".join(screen) + "\n")


if __name__ == "__main__":
    main()
