#!/bin/bash
# Oracle'ı kapatır, 2-3 GB belleği boşaltır. Veriler kalır.
docker stop -t 60 ucus-oracle > /dev/null
[ -z "$(docker ps -q)" ] && colima stop > /dev/null 2>&1   # başka kapsayıcı açıksa Colima'ya dokunma
echo "Oracle kapandı."
