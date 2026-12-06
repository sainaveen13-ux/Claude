"""Run on the PC: python gen_voice.py scripts.json outdir  (needs: pip install edge-tts). Free, no key."""
import asyncio, json, sys, os
import edge_tts
VOICE = os.environ.get("PC_VOICE_NAME", "en-US-AndrewNeural"); RATE = os.environ.get("PC_RATE", "+14%")
async def one(name, text, out):
    com = edge_tts.Communicate(text, VOICE, rate=RATE, boundary="WordBoundary")
    audio = bytearray(); words = []
    async for ch in com.stream():
        if ch["type"] == "audio": audio += ch["data"]
        elif ch["type"] == "WordBoundary":
            words.append(dict(t=ch["text"], s=ch["offset"] / 1e7, e=(ch["offset"] + ch["duration"]) / 1e7))
    open(os.path.join(out, name + ".mp3"), "wb").write(audio)
    json.dump(dict(words=words, voice=VOICE, rate=RATE), open(os.path.join(out, name + ".json"), "w"))
    print(name, len(words), "words", round(words[-1]["e"], 1), "s")
async def main():
    scripts = json.load(open(sys.argv[1])); out = sys.argv[2]; os.makedirs(out, exist_ok=True)
    for n, t in scripts.items(): await one(n, t, out)
asyncio.run(main())
