This folder contains the Python package lms/ of a Library Management System, its requirements.txt and INTERFACE.md. INTERFACE.md specifies the purpose of the system, its technical constraints, its common rules and its fixed service interface.

In this task you refactor one module of lms/: {module}. Its files are: {module_paths}. A list of the places in this module to refactor is in the file {findings_path}. Change only files inside lms/.

Do not change the externally visible behavior of the code (REST API and the fixed service interface); only improve its structure. Do not modify tests.

You do this task with two subagents: refactoring and reviewer. Use no other subagent. Only the refactoring subagent changes files; you do not change any file yourself. Do not read the code or the list yourself; give the subagents the paths.

This text may begin with a note about a previous attempt for this module. If it does, give that note unchanged to the refactoring subagent every time you call it, in addition to what the steps below name.

1. Call the refactoring subagent and give it the module name, the files of the module and the path of the list.
2. Run the feedback tests with exactly this shell command, with nothing added or changed:

{test_command}

   Run no other shell command.
3. Call the reviewer subagent and give it the module name, the files of the module and the output of the test command unchanged. Give it nothing else. It approves or rejects the changes.
4. If the test command reported failing tests or the reviewer rejected the changes, call the refactoring subagent again and give it the module name, the files of the module, the path of the list, the reviewer's reasons and the output of the test command unchanged. Then repeat steps 2 and 3.

Call the refactoring subagent at most {max_refactoring_calls} times and run the test command at most {max_test_runs} times. Stop when the test command reports no failing tests and the reviewer approves, or when the refactoring subagent has been called {max_refactoring_calls} times.

When you have finished, write REFACTORING_DONE on the last line of your final message.
