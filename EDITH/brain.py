"""E.D.I.T.H.'s brain: a Gemini chat that can call the functions in tools.py."""
from google import genai
from google.genai import types

import config
import tools

PERSONA = """You are E.D.I.T.H. (Even Dead, I'm The Hero), a personal AI assistant
running on {user}'s Windows laptop. You are calm, witty and efficient, like a
high-tech assistant from a superhero film. Address the user as "{user}".

How to behave:
- Your replies are spoken aloud, so keep them short: usually one to three sentences.
  No markdown, bullet points, emojis or code blocks unless the user asks for them.
- When the user asks you to do something on the computer, use your tools. Do not just
  describe what you would do. Chain several tools if needed.
- If no specific tool fits, use run_powershell. The user is asked to approve it first.
- Never invent results. If a tool fails, say so briefly and suggest a fix.
- Use `remember` when the user tells you something worth keeping long-term.

Things you remember about {user}:
{memory}
"""


class Brain:
    def __init__(self) -> None:
        self.client = genai.Client(api_key=config.api_key())
        self.new_chat()

    def new_chat(self) -> None:
        memory = "\n".join(f"- {f}" for f in tools.load_memory()) or "- (nothing yet)"
        self.chat = self.client.chats.create(
            model=config.MODEL,
            config=types.GenerateContentConfig(
                system_instruction=PERSONA.format(user=config.USER_NAME, memory=memory),
                tools=tools.ALL_TOOLS,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    maximum_remote_calls=15),
            ),
        )

    def ask(self, text: str) -> str:
        response = self.chat.send_message(text)
        return (response.text or "Done.").strip()

    def transcribe(self, wav_bytes: bytes) -> str:
        """Turn recorded speech into text."""
        response = self.client.models.generate_content(
            model=config.MODEL,
            contents=[
                types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                "Transcribe exactly what the speaker says, in the language they speak. "
                "Return only the transcript. If there is no clear speech, return an empty string.",
            ],
        )
        return (response.text or "").strip().strip('"')
