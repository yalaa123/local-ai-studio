# Local AI Studio

A Windows desktop app that runs AI chat, image, video and 3D models on my own PC, in one window. No cloud services or API keys.

![The Create screen, with tabs for image, edit, 3D and video](images/create.png)

![The Chat screen, using a model that runs on the PC](images/chat.png)

## What it does

- **Chat** with a local model through [Ollama](https://ollama.com)
- **Text to image** with Z-Image Turbo
- **Image editing** with FLUX 3 Klein
- **Text or image to video** with Wan 2.2
- **Image or text to 3D** with TRELLIS.2, with a built-in viewer
- **Phone access** over home Wi-Fi, protected by a PIN
- Starts and stops ComfyUI by itself in the background

## What I did

- **Set up the models:** downloaded and installed them, and got them running on a 12 GB graphics card
- **Set up the workflows:** started from ComfyUI's templates and adjusted some of them
- **Decided how the app works:** chat, images, video and 3D in one place, everything local and free, and phone access that needs a PIN and only works on home Wi-Fi
- **Tested it:** used the app and decided what to change

The code was written with Claude, an AI assistant.

## How it works

The app is written in Python with PySide6. It sends image, video and 3D jobs to [ComfyUI](https://github.com/comfyanonymous/ComfyUI) and chat messages to Ollama, both running on the same PC.

The graphics card has 12 GB of memory, which isn't enough for every model at once. The app unloads the chat model before it generates an image or video, and frees ComfyUI's models before it loads the chat model.

| Part | File |
|---|---|
| Main window | `studio/window.py`, `studio/web/` |
| Settings for each model | `studio/modes.py` |
| ComfyUI connection | `studio/comfy.py` |
| Ollama chat | `studio/chat.py` |
| Phone access | `studio/phone.py` |
| Tests | `tests/test_studio.py` |

## Requirements

- Windows and an NVIDIA graphics card (built and tested on an RTX 5070 12 GB)
- [ComfyUI](https://github.com/comfyanonymous/ComfyUI), installed in a folder called `ComfyUI` next to this one, with its own `venv`
- [Ollama](https://ollama.com/download/windows) for chat
- The model files, which are not included here. Their names are in `studio/workflows/`

## Run it

1. Run `setup.bat` once.
2. For chat, download a model with Ollama, for example `ollama pull qwen3.5:9b`. Any chat model you've downloaded works.
3. Open `Start AI Studio.bat`.
