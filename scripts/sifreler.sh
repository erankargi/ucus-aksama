# .env yoksa rastgele şifrelerle oluşturur. Diğer betikler "source" ile kullanır.
[ -f .env ] || { umask 077; for a in ORACLE_PASSWORD APP_USER_PASSWORD TEST_USER_PASSWORD; do echo "$a=$(openssl rand -hex 12)"; done > .env; echo "APP_USER=ucus" >> .env; umask 022; }
grep -q '^TEST_USER_PASSWORD=' .env || echo "TEST_USER_PASSWORD=$(openssl rand -hex 12)" >> .env
