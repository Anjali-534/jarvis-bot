"""The two guided recordings, without a window of their own: the Settings window and the chat window's Settings panel
both run them in a background thread.

    train_wake(say, progress, stopped)      -> what to show at the end ("Hey Jarvis" training)
    set_up_my_voice(say, progress, stopped) -> what to show at the end (My voice: engine, consent, sentences)

say(text): what the user should do now. progress(0..1). stopped(): the user pressed Stop.
"""
import time

import config

WAKE_DONE = "Hey Jarvis training is done! "
VOICE_DONE = "My voice is set up! Turn the switch on, then Save. (This is not the Hey Jarvis training.)"


def beep():
    try:
        import winsound

        winsound.Beep(880, 120)
    except Exception:
        pass


def _open_mic():
    from jarvis import audio

    mic = audio.MicStream()
    try:
        detector = audio.SpeechDetector()
        detector.calibrate([mic.read() for _ in range(25)])
    except Exception:
        mic.close()
        raise
    return mic, detector


def train_wake(say, progress, stopped):
    from jarvis import wake_training

    say("Getting the microphone ready...")
    mic, detector = _open_mic()
    try:
        folder = wake_training.record_session(
            wake_training.Recorder(mic, detector), say, lambda done, total, label: progress(done / total),
            beep=beep, hinglish=False, stopped=stopped)
    finally:
        mic.close()
    if folder is None:
        return "Stopped. Nothing was changed."
    say("Recorded. Training on your voice (about 4 minutes)...")
    return WAKE_DONE + wake_training.describe(wake_training.train_session(folder), hinglish=False)


def download_engine(say, progress, stopped):
    from jarvis import my_voice

    progress(0)
    say(f"Step 1 of 3: downloading the engine ({my_voice.engine_mb()} MB)...")
    my_voice.download_engine(say, fraction=progress, should_stop=stopped)
    return "Engine downloaded. Next: press 'Set up my voice' and read the consent sentence."


def set_up_my_voice(say, progress, stopped):
    import numpy as np

    from jarvis import audio, my_voice, speaker, stt

    if not my_voice.engine_installed():
        try:
            download_engine(say, progress, stopped)
        except my_voice.DownloadStopped as exc:
            return str(exc)
        except Exception as exc:
            return (f"Step 1 (the engine download) failed: {my_voice.download_error(exc)}. Nothing was "
                    "installed. Details are in the log (tray > Open logs).")
        progress(0)
    enrolled = speaker.enrolled()
    if enrolled is None:
        return "First train 'Hey Jarvis' in the Hey Jarvis tab: that's how Jarvis knows the consent is you."
    recognizer = stt.make(language=config.SPEECH_LANGUAGE)
    mic, detector = _open_mic()
    try:
        def record():
            mic.flush()
            return audio.record_phrase(mic.read, detector, timeout=8, phrase_limit=15, should_stop=stopped)

        if my_voice.consent() is None:
            sentence = my_voice.consent_sentence()
            for attempt in range(2):
                say(f"Step 2 of 3 (try {attempt + 1} of 2): read this aloud:\n\n{sentence}")
                pcm = record()
                if stopped():
                    return "Stopped. Nothing was kept."
                heard = my_voice.hear(pcm, recognizer.transcribe) if pcm else []
                result = my_voice.verify_consent(np.frombuffer(pcm, dtype=np.int16), heard, sentence,
                                                 reference=enrolled)
                if result.ok:
                    my_voice.save_consent(sentence, result.heard, result)
                    break
                say(my_voice.consent_feedback(result))
                time.sleep(4)
            if my_voice.consent() is None:
                return "The consent couldn't be verified, so nothing was kept."
        lines = my_voice.SAMPLE_LINES
        for i, line in enumerate(lines):
            if my_voice.sample_seconds() >= 75:
                break
            progress(i / len(lines))
            say(f"Step 3 of 3: read this ({i + 1} of {len(lines)}):\n\n{line}")
            pcm = record()
            if stopped():
                return "Stopped. Press 'Set up my voice' to continue later."
            if pcm and not my_voice.add_sample(np.frombuffer(pcm, dtype=np.int16), "mic", reference=enrolled).same:
                say("That didn't sound like you, so it was skipped.")
    finally:
        mic.close()
    say("Working out your voice...")
    if not my_voice.finish_setup():
        return "A bit more recording is needed: press 'Set up my voice' again."
    progress(1)
    return VOICE_DONE


def test_my_voice(say, progress, stopped):
    import threading

    from jarvis import my_voice, tts

    say("Making a test line in your voice (slow on this PC, please wait)...")
    if not my_voice.ready():
        return "Set up your voice first."
    engine = tts.EdgeTTS()
    samples, rate = my_voice.render("Hello! This is how I sound in your voice.", engine, threads=4)
    tts.Player().play_pcm(samples.tobytes(), rate, threading.Event(), even=True)
    return f"Played. Speed: {my_voice.speed().get('rtf', 0):.1f}x real time."


def wake_state():
    """One line about the wake word training, for both windows."""
    from jarvis import wake_training

    loaded = wake_training.load()
    if loaded is None:
        return "Not trained yet: Jarvis uses the standard 'Hey Jarvis' model."
    info = loaded[1]
    report = info.get("report") or {}
    text = f"Trained for your voice on {str(info.get('trained', ''))[:10]}."
    mics = [m for m in (info.get("mics") or {}) if m]
    if mics:
        text += " Mics trained: " + ", ".join(mics) + "."
    if report:
        text += " " + wake_training.describe(report, hinglish=False)
    return text


def my_voice_state():
    from jarvis import my_voice

    return {
        "no_engine": "Not set up. 'Set up my voice' downloads the engine first, then asks for the consent sentence.",
        "no_consent": "Engine downloaded. Press 'Set up my voice' and read the consent sentence.",
        "no_samples": "Consent given. Press 'Set up my voice' again to record the sentences.",
        "ready": "Set up. Turn the switch on to use it.", "on": "On.",
    }.get(my_voice.status(), "")
