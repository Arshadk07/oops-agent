# Builds the throwaway demo project used by docs/demo.tape.
mkdir -p shop-api/src/utils && cd shop-api
for i in 1 2 3 4 5 6; do printf 'def helper_%d(x):\n    return x * %d\n' $i $i > src/utils/helper_$i.py; done
printf 'from utils import helper_1\n' > src/app.py
printf '# shop-api\n' > README.md
git init -q && git add -A && git -c user.name=demo -c user.email=demo@example.com commit -qm init
printf '# shop-api\n\nTODO: my notes, not committed yet\n' > README.md
python "$OOPS_REPO/docs/demo_agent.py" setup
