# fix-tool-receipt-ordering-deadlock

In the PR 2 benchmark the GLM Worker received all 15 model responses. Two read_file calls on /run_history/ completed, but a third read_file on /large_tool_results/ waited in ToolBatch.slot for a predecessor that had already returned. Cover this ordering bug in the shared Worker with a provider-independent regression.
