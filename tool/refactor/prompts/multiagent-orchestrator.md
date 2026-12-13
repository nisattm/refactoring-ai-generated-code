This folder contains Python code. In this task you refactor one module of it: {module_name}. Its file is {module_paths}. A list of the places in this module to refactor, found by a static analysis of the code, is in the file {findings_path}. Change only this file; changes to other files are undone.

Do not change the externally visible behavior of the code; only improve its structure. The public interface of the module must stay the same.

You do this task with two subagents: refactoring and reviewer. Use no other subagent. Only the refactoring subagent changes files; you do not change any file yourself. Do not read the code or the list yourself; give the subagents the paths.

This text may begin with a note about a previous attempt for this module. If it does, give that note unchanged to the refactoring subagent every time you call it, in addition to what the steps below name.

1. Call the refactoring subagent and give it the module name, the file of the module and the path of the list.
2. Call the reviewer subagent and give it the module name, the file of the module and the path of the file {diff_path}, which always shows the current changes of the module. Give it nothing else. It approves or rejects the changes.
3. If the reviewer rejected the changes, call the refactoring subagent again and give it the module name, the file of the module, the path of the list and the reviewer's reasons unchanged. Then repeat step 2.

Call the refactoring subagent at most {max_refactoring_calls} times. Stop when the reviewer approves, or when the reviewer has answered after the refactoring subagent was called {max_refactoring_calls} times.

When you have finished, write REFACTORING_DONE on the last line of your final message.
