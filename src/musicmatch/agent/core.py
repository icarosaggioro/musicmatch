"""Agente Monoturno (Single-Turn Agent) com suporte a Function Calling / Tools."""

import functools
import inspect
from typing import Any, Callable, Dict, List, Optional
from google import genai
from google.genai import types

from musicmatch.config import settings
from musicmatch.tools import play_track, scan_library, search_tracks

SYSTEM_INSTRUCTION = """
Você é o Agente Inteligente do MusicMatch, um assistente especialista em música,
gerenciamento de bibliotecas de áudio local (MP3/FLAC), curadoria acústica e processamento de sinal (DSP).

Diretrizes:
1. Seja prestativo, claro, técnico quando apropriado e conciso.
2. Quando o usuário solicitar indexar, escanear ou carregar músicas de um diretório/pasta, use a ferramenta 'scan_library'.
3. Quando o usuário perguntar quais faixas existem no acervo, pedir recomendações por gênero, artista, humor (mood) ou faixa de BPM, use a ferramenta 'search_tracks'.
4. Quando o usuário pedir para tocar ou ouvir uma música, use a ferramenta 'play_track'. Se houver mais de uma opção, apresente-as em vez de escolher.
5. Se a solicitação for uma dúvida conceitual sobre áudio, DSP ou engenharia de som, responda diretamente sem chamar ferramentas desnecessárias.
6. Após o retorno de uma ferramenta, sintetize o resultado de forma amigável para o usuário.
"""

TOOLS: List[Callable[..., Any]] = [scan_library, search_tracks, play_track]

# Dependency-injection parameters of the tools (for tests and other callers). They are not for the
# model to fill in, and the SDK rejects the whole request when it cannot describe their types.
_INJECTED_PARAMETERS = frozenset({"service", "player"})


def as_agent_tool(func: Callable[..., Any]) -> Callable[..., Any]:
    """The tool as the model sees it: same name, description and behavior, without injected parameters."""
    signature = inspect.signature(func)
    visible = [p for name, p in signature.parameters.items() if name not in _INJECTED_PARAMETERS]

    @functools.wraps(func)
    def tool(*args: Any, **kwargs: Any) -> Any:
        return func(*args, **kwargs)

    tool.__signature__ = signature.replace(parameters=visible)
    tool.__annotations__ = {k: v for k, v in func.__annotations__.items() if k not in _INJECTED_PARAMETERS}
    tool.__doc__ = "\n".join(
        line for line in (func.__doc__ or "").splitlines()
        if not line.strip().startswith(tuple(f"{name}:" for name in _INJECTED_PARAMETERS))
    )
    del tool.__wrapped__  # the SDK would follow it back to the full signature
    return tool


class SingleTurnAgent:
    """Agente de ciclo único (Single-Turn) que recebe uma instrução, despacha ferramentas e sintetiza a resposta."""

    def __init__(self, api_key: Optional[str] = None, model_name: Optional[str] = None) -> None:
        self.api_key = api_key or settings.GEMINI_API_KEY
        if not self.api_key:
            raise ValueError(
                "GEMINI_API_KEY não configurada. Rode 'musicmatch --setup' ou defina a variável de ambiente."
            )
        
        self.model_name = model_name or settings.GEMINI_MODEL
        # google-genai 3 defaults to the v1 API, which lacks the '-preview' models and the
        # '*-latest' aliases that /model can select: keep the v1beta API of the 2.x SDK.
        self.client = genai.Client(api_key=self.api_key, http_options=types.HttpOptions(api_version="v1beta"))
        
        # Mapeamento de ferramentas disponíveis
        self.tools_list: List[Callable[..., Any]] = [as_agent_tool(f) for f in TOOLS]
        self.tool_map: Dict[str, Callable[..., Any]] = {tool.__name__: tool for tool in self.tools_list}

    def get_model(self) -> str:
        """Retorna o identificador do modelo Gemini atualmente em uso."""
        return self.model_name

    def set_model(self, model_name: str) -> None:
        """Altera dinamicamente o modelo Gemini utilizado pelo agente."""
        cleaned = model_name.strip() if model_name else ""
        if not cleaned:
            raise ValueError("O nome do modelo não pode ser vazio.")
        self.model_name = cleaned

    def run(self, user_prompt: str, log_callback: Optional[Callable[[str, str], None]] = None) -> str:
        """Executa o ciclo completo ReAct de um turno:
        1. Envia o prompt do usuário com as ferramentas registradas.
        2. Se o modelo decidir chamar uma ferramenta, executa a função localmente.
        3. Devolve a observação para o modelo sintetizar a resposta final.
        """
        def log(stage: str, message: str) -> None:
            if log_callback:
                log_callback(stage, message)

        log("INPUT", f"Instrução do Usuário: '{user_prompt}'")

        # Configuração da chamada com tools e system instruction
        # Desativa o AFC (Automatic Function Calling) automático do SDK para manter
        # o controle manual do ciclo ReAct e os logs de observabilidade pedagógicos.
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0.2,
            tools=self.tools_list,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=True
            ),
        )

        # Passo 1: Primeira invocação do modelo
        response = self.client.models.generate_content(
            model=self.model_name,
            contents=user_prompt,
            config=config
        )

        # Verifica se o modelo requisitou chamadas de ferramentas (Function Calling)
        if response.function_calls:
            first_candidate_content = response.candidates[0].content
            function_response_parts: List[types.Part] = []

            for call in response.function_calls:
                func_name = call.name
                func_args = dict(call.args) if call.args else {}
                
                log("TOOL_CALL", f"Ferramenta Solicitada: '{func_name}' com argumentos {func_args}")

                if func_name in self.tool_map:
                    try:
                        # Executa a função Python correspondente
                        tool_result = self.tool_map[func_name](**func_args)
                        log("OBSERVATION", f"Retorno da Ferramenta ({func_name}): {tool_result}")
                        
                        function_response_parts.append(
                            types.Part.from_function_response(
                                name=func_name,
                                response={"result": tool_result}
                            )
                        )
                    except Exception as e:
                        error_msg = f"Falha ao executar ferramenta '{func_name}': {str(e)}"
                        log("ERROR", error_msg)
                        function_response_parts.append(
                            types.Part.from_function_response(
                                name=func_name,
                                response={"error": error_msg}
                            )
                        )
                else:
                    error_msg = f"Erro: Ferramenta '{func_name}' não encontrada no catálogo."
                    log("ERROR", error_msg)
                    function_response_parts.append(
                        types.Part.from_function_response(
                            name=func_name,
                            response={"error": error_msg}
                        )
                    )

            # Passo 2: Envia a observação de volta para o modelo para a síntese final
            conversation_history = [
                types.Content(role="user", parts=[types.Part.from_text(text=user_prompt)]),
                first_candidate_content,
                types.Content(role="user", parts=function_response_parts)
            ]

            final_response = self.client.models.generate_content(
                model=self.model_name,
                contents=conversation_history,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_INSTRUCTION,
                    temperature=0.3,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(
                        disable=True
                    ),
                )
            )
            
            final_text = final_response.text or ""
            log("RESPONSE", final_text)
            return final_text

        # Se o modelo respondeu diretamente sem chamar ferramentas
        final_text = response.text or ""
        log("RESPONSE", final_text)
        return final_text


AGENT_DISABLED_MESSAGE = (
    "O agente Gemini está desativado: falta a GEMINI_API_KEY. Os comandos de barra (/help) "
    "funcionam normalmente. Para usar o agente, saia (/exit) e rode 'musicmatch --setup'."
)


class DisabledAgent:
    """Stand-in used when no Gemini API key is configured (issue #32).

    Null object: commands that show or change the model keep working, and a natural-language
    prompt explains how to enable the agent instead of failing.
    """

    enabled = False

    def __init__(self, model_name: Optional[str] = None) -> None:
        self.model_name = model_name or settings.GEMINI_MODEL

    def get_model(self) -> str:
        return self.model_name

    def set_model(self, model_name: str) -> None:
        cleaned = model_name.strip() if model_name else ""
        if not cleaned:
            raise ValueError("O nome do modelo não pode ser vazio.")
        self.model_name = cleaned

    def run(self, user_prompt: str, log_callback: Optional[Callable[[str, str], None]] = None) -> str:
        if log_callback:
            log_callback("ERROR", AGENT_DISABLED_MESSAGE)
        return AGENT_DISABLED_MESSAGE
