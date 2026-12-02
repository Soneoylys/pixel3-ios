#!/usr/bin/env python3
"""Use IIG's legacy wire layout when building the Darwin 22 kernel."""

import os
from pathlib import Path
import re
import subprocess
import sys


BLOCK_LINE = rb"(?!^[ \t]*#[ \t]*(?:if|ifdef|ifndef|elif|else|endif)\b)[^\n]*\n"
KERNEL_BLOCK = re.compile(
    rb"^#ifdef KERNEL\n"
    rb"(?P<kernel>(?:" + BLOCK_LINE + rb")*)"
    rb"(?:^#else /\* KERNEL \*/\n(?P<legacy>(?:" + BLOCK_LINE + rb")*))?"
    rb"^#endif /\* KERNEL \*/\n",
    re.MULTILINE,
)
EXTRA_FIELD = b", .kernelContent = &buf.msg.content.__hdr"
NEW_LAYOUT = re.compile(rb"\b(?:kernelContent|messageContent)\b")
MESSAGE_TYPE = re.compile(rb"const (?:struct )?(\w+_Msg) \* message(;| = rpc\.message;)")
LEGACY_PARSER = {
    b"IORPCMessage * msg = rpc.kernelContent;":
        b"IORPCMessage * msg = IORPCMessageFromMach(rpc.message, false);",
    b"message = rpc.kernelContent;":
        b"message = IORPCMessageFromMach(rpc.reply, false);",
    b"replyMessage = rpc.rpc.kernelContent;":
        b"replyMessage = IORPCMessageFromMach(rpc.rpc.reply, false);",
    b"#define MESSAGE_CONTENT(__field) (messageContent->__field)":
        b"#define MESSAGE_CONTENT(__field) (message->content.__field)",
}


def legacy_block(match):
    """Select only recognized IIG layout branches. Keep their output verbatim."""
    modern = b" ".join(match["kernel"].split())
    original = match["legacy"]
    if original is None:
        if re.fullmatch(rb"const struct \w+_Msg_Content \* kernelContent;", modern):
            return b""
        if modern == b"rpc.kernelContent = &msg->content.__hdr;":
            return b""
        return match[0]

    legacy = b" ".join(original.split())
    if modern in LEGACY_PARSER and legacy == LEGACY_PARSER[modern]:
        return original
    if modern.startswith(b"IORPC rpc = { .message = &buf.msg.mach, ") and (
        EXTRA_FIELD in modern and legacy == modern.replace(EXTRA_FIELD, b"", 1)
    ):
        return original

    lines = match["kernel"].strip().splitlines()
    if lines:
        message = MESSAGE_TYPE.fullmatch(b" ".join(lines[0].split()))
        if message and (
            legacy == b" ".join(lines[0].split()).replace(
                message[1] + b" ", message[1] + b"_With_Content ", 1
            )
        ):
            expected_ptr = b"const " + message[1] + b"_Content * messageContent = rpc.kernelContent;"
            if len(lines) == 1 or (
                len(lines) == 2 and b" ".join(lines[1].split()) == expected_ptr
            ):
                return original

    return match[0]


def normalize(source):
    result = KERNEL_BLOCK.sub(legacy_block, source)
    remaining = NEW_LAYOUT.search(result)
    if remaining:
        line = result.count(b"\n", 0, remaining.start()) + 1
        name = remaining[0].decode("ascii")
        raise ValueError(f"unrecognized IIG {name} at implementation line {line}")
    return result


def main(args):
    tool_options = args[:args.index("--")] if "--" in args else args
    output = None
    if "--impl" in tool_options:
        index = tool_options.index("--impl")
        if index + 1 == len(tool_options):
            raise ValueError("--impl requires an output path")
        output = Path(tool_options[index + 1])

    subprocess.run([os.environ["IOS16_IIG"], *args], check=True)
    if output and output.name.endswith(".iig.cpp"):
        modern = output.read_bytes()
        legacy = normalize(modern)
        if legacy != modern:
            output.write_bytes(legacy)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode if error.returncode > 0 else 128 - error.returncode)
    except (KeyError, OSError, ValueError) as error:
        sys.exit(f"Darwin 22 IIG adapter: {error}")
