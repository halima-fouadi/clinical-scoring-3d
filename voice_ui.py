"""English voice-comment controls for the scoring app."""
from pathlib import Path
import hashlib
import streamlit as st
from voice_comments import DictationError, LocalTranscriber, append_transcript
ROOT = Path(__file__).resolve().parent
SHARED_MODEL_CACHE = ROOT.parent / '.speech_models'
MODEL_CACHE = SHARED_MODEL_CACHE if SHARED_MODEL_CACHE.is_dir() else ROOT / '.speech_models'

@st.cache_resource(show_spinner=False)
def local_transcriber() -> LocalTranscriber:
    return LocalTranscriber(MODEL_CACHE)


def remember_comment(comment_key: str) -> None:
    st.session_state.setdefault("comment_drafts", {})[comment_key] = st.session_state[comment_key]


def reset_recorder(scope: str, status_key: str) -> None:
    versions = st.session_state.setdefault("recorder_versions", {})
    versions[scope] = versions.get(scope, 0) + 1
    st.session_state.pop(status_key, None)


def transcribe_comment(audio_key: str, comment_key: str, status_key: str) -> None:
    recording = st.session_state.get(audio_key)
    if recording is None:
        return
    audio = recording.getvalue()
    digest = hashlib.sha256(audio).hexdigest()
    previous = st.session_state.get(status_key, {})
    if previous.get("digest") == digest:
        return
    try:
        with st.spinner("Transcribing… The speech model is downloaded on first use."):
            result = local_transcriber().transcribe(audio)
    except DictationError as error:
        st.session_state[status_key] = {"error": str(error)}
    except Exception:
        st.session_state[status_key] = {"error": "Transcription failed. An Internet connection is required "
                                     "to download the model on first use. "
                                     "Please retry or type your comment."}
    else:
        st.session_state[comment_key] = append_transcript(st.session_state.get(comment_key, ""), result.text)
        remember_comment(comment_key)
        st.session_state[status_key] = {"digest": digest, "language": result.language}


def render_voice_comment(scope, comment_key):
    recorder_version = st.session_state.setdefault('recorder_versions', {}).get(scope, 0)
    audio_key, status_key = f'audio_{scope}_{recorder_version}', f'dictation_{scope}'
    st.markdown("**Voice comment**")
    recording = st.audio_input("Record the physician's comment", sample_rate=None, key=audio_key)
    st.button("Reset microphone", key=f"reset_audio_{scope}",
              on_click=reset_recorder, args=(scope, status_key))
    with st.expander("Microphone not working?"):
        st.markdown("Open the app at **http://localhost:8503** locally, or use its **HTTPS** link "
                    "online. Allow **microphone** access in your browser's site settings and select "
                    "the correct input device. Also check microphone access in Windows privacy "
                    "settings. Close other apps using the microphone, then click **Reset microphone**.")
    st.caption("Speak in your preferred language (up to 3 minutes), then click Transcribe. "
               "The text is added to your comment: review it before saving the assessment.")
    status = st.session_state.get(status_key, {})
    already_transcribed = (recording is not None and
                           status.get("digest") == hashlib.sha256(recording.getvalue()).hexdigest())
    st.button("Transcribe in spoken language", key=f"transcribe_{scope}",
              disabled=recording is None or already_transcribed, on_click=transcribe_comment,
              args=(audio_key, comment_key, status_key))
    if status.get("error"):
        st.warning(status["error"])
    elif already_transcribed:
        st.success(f"Transcription added to your comment. Detected language: {status['language']}.")
