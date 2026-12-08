"""
Command: run — Execute an agent bundle or protocol file.
"""

import asyncio
import json
from pathlib import Path

from agenarc.protocol.loader import LoaderError
from agenarc.runtime import AgentRuntime

from . import print_error, print_success


def command_run(file: Path, input_json: str | None = None, mode: str = "async", verbose: bool = False) -> int:
    """
    Execute an agent bundle or protocol file.

    Args:
        file: Path to agent bundle (.agrc) or protocol (.json)
        input_json: Initial input as JSON string
        mode: Execution mode
        verbose: Verbose output flag

    Returns:
        Exit code (0 for success, 1 for failure)
    """
    # Parse initial inputs
    initial_inputs = {}
    if input_json:
        try:
            initial_inputs = json.loads(input_json)
        except json.JSONDecodeError as e:
            print_error(f"Invalid JSON in --input: {e}")
            return 1

    runtime = AgentRuntime(source=file, mode=mode, verbose=verbose)
    try:
        runtime.prepare_sync()
    except LoaderError as e:
        print_error(f"Failed to load protocol: {e}")
        return 1
    except ValueError as e:
        print_error(f"Invalid protocol: {e}")
        return 1

    if verbose:
        print(f"  Loading agent from {runtime.protocol_path}...")
        print(f"Executing graph (mode={mode})...")

    async def _run() -> object:
        async with runtime:
            return await runtime.run(initial_inputs=initial_inputs, mode=mode)

    try:
        result: object = asyncio.run(_run())
    except Exception as e:
        print_error(f"Execution failed: {e}")
        if verbose:
            import traceback

            traceback.print_exc()
        return 1

    from agenarc.engine.executor import GraphResult

    assert isinstance(result, GraphResult)

    # Print results
    if verbose:
        print(f"\nExecution completed in {result.duration_ms:.2f}ms")
        print(f"Status: {result.status}")

        if result.error:
            print(f"Error: {result.error}")

        print("\nNode Results:")
        for node_id, node_result in result.node_results.items():
            status = node_result.status.name
            outputs = node_result.outputs
            print(f"  {node_id}: {status}")
            if outputs:
                print(f"    Outputs: {json.dumps(outputs, default=str)}")

    else:
        # Simple output
        if result.status == "success":
            print_success(f"Execution completed in {result.duration_ms:.2f}ms")
            return 0
        else:
            print_error(f"Execution {result.status}")
            if result.error:
                print_error(str(result.error))
            return 1

    return 0
