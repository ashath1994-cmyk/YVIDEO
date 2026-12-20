import asyncio
import os
import tempfile
import requests
import edge_tts
import gradio as gr
from moviepy import (
    AudioFileClip,
    ImageClip,
    VideoFileClip,
    concatenate_videoclips,
)

# Set your free Pixabay API key here or via environment variable
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY", "YOUR_PIXABAY_API_KEY")

ASPECT_RATIOS = {
    "Horizontal (16:9 — YouTube)": (1920, 1080),
    "Vertical (9:16 — Shorts/Reels)": (1080, 1920),
}

VOICES = [
    "en-US-AriaNeural",
    "en-US-GuyNeural",
    "en-IN-NeerjaNeural",
    "en-IN-PrabhatNeural",
    "en-GB-SoniaNeural",
]


def fit_to_canvas(clip, target_w: int, target_h: int):
    """Scale clip to fill target canvas and center-crop (no black bars)."""
    src_w, src_h = clip.size
    scale = max(target_w / src_w, target_h / src_h)
    new_w, new_h = int(round(src_w * scale)), int(round(src_h * scale))
    clip = clip.resized((new_w, new_h))

    x1 = (new_w - target_w) // 2
    y1 = (new_h - target_h) // 2
    return clip.cropped(x1=x1, y1=y1, width=target_w, height=target_h)


def fetch_pixabay_media(query: str, out_dir: str, index: int, orientation: str):
    """Fetch a free video from Pixabay; fall back to a photo if no video matches."""
    # 1. Try video first
    vid_resp = requests.get(
        "https://pixabay.com/api/videos/",
        params={
            "key": PIXABAY_API_KEY,
            "q": query,
            "video_type": "film",
            "per_page": 5,
            "safesearch": "true",
        },
        timeout=20,
    )
    vid_resp.raise_for_status()
    hits = vid_resp.json().get("hits", [])

    if hits:
        videos = hits[0].get("videos", {})
        video_url = videos.get("large", {}).get("url") or videos.get("medium", {}).get("url")
        if video_url:
            path = os.path.join(out_dir, f"media_{index}.mp4")
            with requests.get(video_url, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        f.write(chunk)
            return path, "video"

    # 2. Fallback to image
    img_resp = requests.get(
        "https://pixabay.com/api/",
        params={
            "key": PIXABAY_API_KEY,
            "q": query,
            "image_type": "photo",
            "orientation": orientation,  # "horizontal" or "vertical"
            "per_page": 5,
            "safesearch": "true",
        },
        timeout=20,
    )
    img_resp.raise_for_status()
    img_hits = img_resp.json().get("hits", [])
    if not img_hits:
        raise ValueError(f"No free Pixabay video or image found for: '{query}'")

    img_url = img_hits[0].get("largeImageURL") or img_hits[0].get("webformatURL")
    path = os.path.join(out_dir, f"media_{index}.jpg")
    with requests.get(img_url, stream=True, timeout=30) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(chunk_size=8192):
                f.write(chunk)
    return path, "image"


async def generate_tts(text: str, voice: str, out_path: str):
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(out_path)


def build_video(scenes_text: str, aspect_label: str, voice: str, api_key: str):
    global PIXABAY_API_KEY
    if api_key.strip():
        PIXABAY_API_KEY = api_key.strip()

    if not PIXABAY_API_KEY or PIXABAY_API_KEY == "YOUR_PIXABAY_API_KEY":
        raise gr.Error("Please paste your free Pixabay API key.")

    # Each line format: narration text | search keyword
    lines = [line.strip() for line in scenes_text.strip().splitlines() if line.strip()]
    if not lines:
        raise gr.Error("Enter at least one scene line.")

    target_w, target_h = ASPECT_RATIOS[aspect_label]
    orientation = "vertical" if target_h > target_w else "horizontal"

    work_dir = tempfile.mkdtemp(prefix="free_vid_")
    clips = []

    try:
        for i, line in enumerate(lines):
            if "|" in line:
                narration, keyword = [p.strip() for p in line.split("|", 1)]
            else:
                narration, keyword = line, " ".join(line.split()[:3])

            audio_path = os.path.join(work_dir, f"voice_{i}.mp3")
            asyncio.run(generate_tts(narration, voice, audio_path))
            audio_clip = AudioFileClip(audio_path)
            duration = audio_clip.duration

            media_path, media_type = fetch_pixabay_media(keyword, work_dir, i, orientation)

            if media_type == "video":
                v_clip = VideoFileClip(media_path).without_audio()
                # Trim if longer than narration, otherwise loop to match
                if v_clip.duration >= duration:
                    v_clip = v_clip.subclipped(0, duration)
                else:
                    loops = int(duration // v_clip.duration) + 1
                    v_clip = concatenate_videoclips([v_clip] * loops).subclipped(0, duration)
            else:
                v_clip = ImageClip(media_path).with_duration(duration)

            v_clip = fit_to_canvas(v_clip, target_w, target_h).with_audio(audio_clip)
            clips.append(v_clip)

        final = concatenate_videoclips(clips, method="compose")
        output_path = os.path.join(work_dir, "output.mp4")
        final.write_videofile(
            output_path,
            fps=30,
            codec="libx264",
            audio_codec="aac",
            threads=4,
            logger=None,
        )
        return output_path
    finally:
        for c in clips:
            c.close()


default_script = (
    "Every morning starts with a quiet breath of fresh air. | sunrise mountains\n"
    "Small daily habits build momentum over time. | person running morning\n"
    "Stay consistent and watch your progress grow. | ocean waves sunset"
)

with gr.Blocks(title="Free Personal Video Maker") as demo:
    gr.Markdown("## Free Personal Video Generator (Vertical & Horizontal)")
    with gr.Row():
        api_key_in = gr.Textbox(
            label="Pixabay API Key (Free)",
            type="password",
            placeholder="Paste your key from pixabay.com/api/docs",
        )
        aspect_in = gr.Radio(
            choices=list(ASPECT_RATIOS.keys()),
            value="Vertical (9:16 — Shorts/Reels)",
            label="Video Format",
        )
        voice_in = gr.Dropdown(choices=VOICES, value=VOICES[0], label="Narrator Voice")

    script_in = gr.Textbox(
        label="Scenes (one per line: Narration text | Search keyword)",
        lines=6,
        value=default_script,
    )
    btn = gr.Button("Generate Video", variant="primary")
    video_out = gr.Video(label="Generated Video")

    btn.click(
        fn=build_video,
        inputs=[script_in, aspect_in, voice_in, api_key_in],
        outputs=video_out,
    )

if __name__ == "__main__":
    demo.launch()
