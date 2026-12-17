"""The chat window: a local page (127.0.0.1 only) that talks to the same Jarvis as the voice loop.

    server.py     the local web server and the API; started with Jarvis, opened from the tray or with --chat
    bridge.py     joins the window to the voice loop's conversation (one history, roasts, mood, memory)
    uploads.py    accepted files (checked by content), size limits, local storage, delete
    documents.py  text out of pdf / docx / pptx / xlsx / csv / txt / md, and pieces that fit the AI
    ocr.py        Windows' offline OCR for pictures and scanned pages
    answer.py     answering about files as Jarvis (vision model for pictures, Gemini first)
    chats.py      past chats for the sidebar
    static/       the page itself (HTML, CSS, JavaScript, the Plus Jakarta Sans font)
"""
