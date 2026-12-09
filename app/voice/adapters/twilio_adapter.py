from xml.sax.saxutils import escape


class TwilioVoiceAdapter:
    """Handles Twilio Voice webhooks, barge-in TwiML generation, and media streams."""

    @staticmethod
    def generate_twiml_greeting(message: str) -> str:
        """Generate TwiML greeting inside <Gather bargeIn='true'> so caller can interrupt mid-sentence."""
        safe_message = escape(message or "")
        twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Gather input="speech" bargeIn="true" timeout="5" speechTimeout="auto" action="/api/v1/voice/twilio/process_speech" method="POST">
        <Say voice="Polly.Aditi">{safe_message} How may I help you today?</Say>
    </Gather>
    <Say voice="Polly.Aditi">I did not hear any question. Please feel free to call back. Goodbye!</Say>
</Response>"""
        return twiml

    @staticmethod
    def generate_twiml_response(response_text: str) -> str:
        """Generate follow-up TwiML turn with barge-in enabled during playback."""
        safe_response = escape(response_text or "")
        twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Gather input="speech" bargeIn="true" timeout="5" speechTimeout="auto" action="/api/v1/voice/twilio/process_speech" method="POST">
        <Say voice="Polly.Aditi">{safe_response} Is there anything else I can help you with?</Say>
    </Gather>
    <Say voice="Polly.Aditi">Thank you for calling Abhishek's AI assistant. Goodbye!</Say>
</Response>"""
        return twiml

    @staticmethod
    def generate_twiml_stream(stream_ws_url: str, greeting: str = "") -> str:
        """Generate TwiML for full-duplex Twilio Media Streams with real-time barge-in."""
        safe_url = escape(stream_ws_url or "")
        say_block = f'    <Say voice="Polly.Aditi">{escape(greeting)}</Say>\n' if greeting else ""
        twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
{say_block}    <Connect>
        <Stream url="{safe_url}" />
    </Connect>
</Response>"""
        return twiml
