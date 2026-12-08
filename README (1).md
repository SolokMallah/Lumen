# Lumen (Python, DuckDuckGo + Gemini)

Live web results and images from DuckDuckGo, AI answers written by Gemini.

## Setup (Windows, Command Prompt)
1. Install Python 3.10 or newer from https://python.org (tick "Add python.exe to PATH"). Open a NEW Command Prompt.
2. Install the search package once:
   ```
   pip install -U ddgs
   ```
3. Get a free Gemini key: https://aistudio.google.com -> "Get API key".
4. Put `server.py` and `index.html` in one folder, then run:
   ```
   cd %USERPROFILE%\OneDrive\Desktop\lumen
   set GEMINI_API_KEY=paste-your-real-key
   python server.py
   ```
5. Open http://localhost:3000

## Notes
- No Brave or Anthropic key needed.
- DuckDuckGo search is unofficial. If it says "rate limited", wait a minute and retry.
- If Gemini says the model was not found, set another model name:
  `set GEMINI_MODEL=gemini-3.5-flash` (see https://ai.google.dev/gemini-api/docs/models)
- Keys stay on your computer. The server only listens on 127.0.0.1.
