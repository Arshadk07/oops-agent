# Regenerate with:  vhs docs/demo.tape   (from the repo root, after `pip install -e .` into .venv)
# Runs in a throwaway folder; the agent turn is scripted (docs/demo_agent.py).
Output docs/demo.gif

Set Shell "bash"
Set FontSize 19
Set Width 1300
Set Height 640
Set Padding 18
Set TypingSpeed 30ms
Set Theme "Catppuccin Mocha"
Set WindowBar Colorful

Hide
Type `export PATH="$PWD/.venv/bin:$PATH" OOPS_REPO=$PWD D=$(mktemp -d) && export OOPS_HOME=$D/.oops && cd $D && source $OOPS_REPO/docs/demo_seed.sh && alias scripted-agent="python $OOPS_REPO/docs/demo_agent.py"`
Enter
Type "PS1='\[\e[1;35m\]shop-api \$\[\e[0m\] ' && clear"
Enter
Sleep 500ms
Show

Type "ls src/utils"
Enter
Sleep 1s
Type "scripted-agent"
Enter
Sleep 2s
Type "ls src/utils"
Enter
Sleep 1500ms
Type "oops"
Enter
Sleep 2s
Type "y"
Enter
Sleep 1500ms
Type "ls src/utils && git status --short"
Enter
Sleep 4s
