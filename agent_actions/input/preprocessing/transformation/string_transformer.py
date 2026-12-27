"""String processing, tokenization, and text chunking utilities."""

import os
from collections.abc import Callable, Iterator
from itertools import accumulate

import tiktoken

from agent_actions.errors import AgentActionsError, ConfigurationError
from agent_actions.input.preprocessing.transformation.markdown_splitter import split_markdown
from agent_actions.input.preprocessing.transformation.signs import inside_signs
from agent_actions.utils.module_loader import load_module_from_directory
from agent_actions.utils.tools_resolver import anchor_to_project_root, parse_udf_call

# Optional dependencies
try:
    import spacy  # type: ignore[import-not-found,import-untyped]

    HAS_SPACY = True
except ImportError:
    HAS_SPACY = False


class StringProcessor:
    """Calls user-defined functions from the tools folder."""

    @staticmethod
    def call_user_function(call_args, tools_path=None, context_data_str=None):
        """Dynamically load and execute a user-defined function from the tools folder."""
        try:
            module_name, function_name, function_args = parse_udf_call(call_args)
            full_function_name = (
                function_name if module_name == function_name else f"{module_name}.{function_name}"
            )

            if not tools_path:
                raise ConfigurationError(
                    f"No tools_path configured — cannot import UDF '{module_name}'. "
                    f"Set 'tool_path' in agent_actions.yml or in the workflow file.",
                    context={
                        "function_name": full_function_name,
                        "operation": "call_user_function",
                    },
                )
            module = load_module_from_directory(module_name, tools_path)
            if module is None:
                raise ImportError(f"No module named '{module_name}' in {tools_path}")
            function = getattr(module, function_name)

            if context_data_str:
                result = function(context_data_str, *function_args)
            else:
                result = function(*function_args)
            return result
        except ImportError as e:
            raise ConfigurationError(
                f"Could not import module for UDF '{function_name}'",
                context={
                    "function_name": function_name,
                    "tools_path": tools_path,
                    "operation": "call_user_function",
                },
                cause=e,
            ) from e
        except AttributeError as e:
            raise ConfigurationError(
                f"Could not find function '{function_name}' in its module",
                context={"function_name": function_name, "operation": "call_user_function"},
                cause=e,
            ) from e
        except ValueError as e:
            raise AgentActionsError(
                f"Error executing user function '{function_name}'",
                context={"function_name": function_name, "operation": "call_user_function"},
                cause=e,
            ) from e


def _edge(may_cut: Callable[[int], bool], start: int, at: int, most: int) -> int | None:
    """The last place to cut after *start* up to *at*, else the next one up to *most*."""
    last = next((i for i in range(at, start, -1) if may_cut(i)), None)
    return last or next((i for i in range(at + 1, most + 1) if may_cut(i)), None)


def _pieces(
    length: int,
    size: int,
    overlap: int,
    between_signs: Callable[[int], bool],
    between_characters: Callable[[int], bool],
) -> Iterator[tuple[int, int]]:
    """Where each piece starts and ends: between two signs, else between two characters.

    A piece is over *size* only when one character alone is.
    """
    start = covered = 0
    while start < length:
        at = min(start + size, length)
        end = _edge(between_signs, start, at, at) or _edge(between_characters, start, at, length)
        assert end is not None  # the end of the text is an edge
        # One that ends with the piece before it is all in it.
        if end > covered:
            yield start, end
            covered = end
        if end == length:
            return
        at = min(start + size - overlap, end)
        start = _edge(between_signs, start, at, end) or end


class Tokenizer:
    """Text tokenization and chunking with multiple split strategies.

    A text that names a special token, such as ``<|endoftext|>``, is counted and split as
    the characters it is written with.
    """

    @staticmethod
    def _encoding(encoding_name: str) -> tiktoken.Encoding:
        try:
            return tiktoken.get_encoding(encoding_name)
        except ValueError as e:
            raise ConfigurationError(
                f"Invalid tiktoken encoding name '{encoding_name}'",
                context={"encoding_name": encoding_name, "operation": "get_encoding"},
                cause=e,
            ) from e

    @staticmethod
    def num_tokens_from_string(string: str, encoding_name: str) -> int:
        """Return the number of tokens in a text string."""
        try:
            return len(Tokenizer._encoding(encoding_name).encode(string, disallowed_special=()))
        except KeyError as e:
            string_preview = string[:100] if len(string) > 100 else string
            raise AgentActionsError(
                "Tokenization error",
                context={
                    "string_preview": string_preview,
                    "encoding_name": encoding_name,
                    "operation": "num_tokens_from_string",
                },
                cause=e,
            ) from e

    @staticmethod
    def split_text_content(
        text: str,
        chunk_size: int,
        overlap: int,
        tokenizer_model: str = "cl100k_base",
        split_method: str = "tiktoken",
    ) -> list[str]:
        """Split text into overlapping chunks using the specified method."""
        if chunk_size <= 0:
            raise ConfigurationError(
                "chunk_size must be a positive integer",
                context={"chunk_size": chunk_size, "operation": "split_text_content"},
            )
        if overlap < 0:
            raise ConfigurationError(
                "overlap cannot be negative",
                context={"overlap": overlap, "operation": "split_text_content"},
            )
        if overlap >= chunk_size and split_method in ("tiktoken", "chars", "markdown"):
            raise ConfigurationError(
                "overlap must be smaller than chunk_size for token/character splits",
                context={
                    "overlap": overlap,
                    "chunk_size": chunk_size,
                    "split_method": split_method,
                    "operation": "split_text_content",
                },
            )
        try:
            if split_method == "tiktoken":
                return Tokenizer._split_with_tiktoken(text, chunk_size, overlap, tokenizer_model)
            if split_method == "chars":
                return Tokenizer._split_by_chars(text, chunk_size, overlap)
            if split_method == "markdown":
                return [chunk.text for chunk in split_markdown(text, chunk_size, overlap)]
            if split_method == "spacy":
                return Tokenizer._split_with_spacy(text, chunk_size, overlap, tokenizer_model)
            return Tokenizer._split_with_custom_method(
                text, chunk_size, overlap, tokenizer_model, split_method
            )
        except KeyError as e:
            text_preview = text[:100] if len(text) > 100 else text
            raise AgentActionsError(
                "Text splitting error",
                context={
                    "text_preview": text_preview,
                    "chunk_size": chunk_size,
                    "overlap": overlap,
                    "split_method": split_method,
                    "operation": "split_text_content",
                },
                cause=e,
            ) from e

    @staticmethod
    def _split_with_tiktoken(
        text: str, chunk_size: int, overlap: int, tokenizer_model: str
    ) -> list[str]:
        encoding = Tokenizer._encoding(tokenizer_model)
        try:
            tokens = encoding.encode(text, disallowed_special=())
        except ValueError as e:
            raise AgentActionsError(
                f"Error encoding text with tiktoken model '{tokenizer_model}'",
                context={"tokenizer_model": tokenizer_model, "operation": "_split_with_tiktoken"},
                cause=e,
            ) from e
        # A token can hold a part of a character: a piece starts and ends between two.
        parts = encoding.decode_tokens_bytes(tokens)
        whole = [part[0] & 0xC0 != 0x80 for part in parts]
        whole.append(True)
        inside = inside_signs(text)
        first = [0, *accumulate(sum(byte & 0xC0 != 0x80 for byte in part) for part in parts)]
        return [
            encoding.decode(tokens[start:end])
            for start, end in _pieces(
                len(tokens),
                chunk_size,
                overlap,
                lambda at: whole[at] and first[at] not in inside,
                lambda at: whole[at],
            )
        ]

    @staticmethod
    def _split_by_chars(text: str, chunk_size: int, overlap: int) -> list[str]:
        inside = inside_signs(text)
        return [
            text[start:end]
            for start, end in _pieces(
                len(text), chunk_size, overlap, lambda at: at not in inside, lambda at: True
            )
        ]

    @staticmethod
    def _split_with_spacy(
        text: str, chunk_size: int, overlap: int, tokenizer_model: str
    ) -> list[str]:
        """Split text using spaCy sentence tokenization."""
        if not HAS_SPACY:
            raise ConfigurationError(
                "spaCy is not installed. "
                "Install with: uv pip install agent-actions[nlp] "
                "or uv pip install spacy>=3.0.0",
                context={"operation": "_split_with_spacy", "split_method": "spacy"},
            )
        try:
            nlp = spacy.load("en_core_web_sm")
        except OSError as e:
            raise ConfigurationError(
                "spaCy model 'en_core_web_sm' is not installed. "
                "Download with: python -m spacy download en_core_web_sm",
                context={"operation": "_split_with_spacy", "model": "en_core_web_sm"},
                cause=e,
            ) from e
        encoding = Tokenizer._encoding(tokenizer_model)
        doc = nlp(text)
        sentences = [sent.text for sent in doc.sents]
        chunks = []
        current_chunk: list[str] = []
        current_length = 0
        for sentence in sentences:
            sentence_tokens = len(encoding.encode(sentence, disallowed_special=()))
            if current_length + sentence_tokens > chunk_size and current_chunk:
                chunks.append(" ".join(current_chunk))
                overlap_sentences = current_chunk[
                    -max(1, int(len(current_chunk) * overlap / chunk_size)) :
                ]
                current_chunk = overlap_sentences
                current_length = sum(
                    len(encoding.encode(s, disallowed_special=())) for s in current_chunk
                )
            current_chunk.append(sentence)
            current_length += sentence_tokens
        if current_chunk:
            chunks.append(" ".join(current_chunk))
        return chunks

    @staticmethod
    def _split_with_custom_method(
        text: str, chunk_size: int, overlap: int, tokenizer_model: str, split_method: str
    ) -> list[str]:
        try:
            tools_path = os.environ.get("TOOLS_PATH") or anchor_to_project_root("tools")
            module = load_module_from_directory(split_method, tools_path)
            function = getattr(module, split_method)
            result: list[str] = function(text, chunk_size, overlap, tokenizer_model)
            return result
        except ImportError as e:
            raise ConfigurationError(
                f"Could not import custom split_method module '{split_method}'",
                context={
                    "split_method": split_method,
                    "tools_path": tools_path,
                    "operation": "_split_with_custom_method",
                },
                cause=e,
            ) from e
        except AttributeError as e:
            raise ConfigurationError(
                f"Could not find custom split_method function '{split_method}' in its module",
                context={"split_method": split_method, "operation": "_split_with_custom_method"},
                cause=e,
            ) from e
        except Exception as e:
            raise AgentActionsError(
                f"Error executing custom split_method '{split_method}'",
                context={"split_method": split_method, "operation": "_split_with_custom_method"},
                cause=e,
            ) from e
