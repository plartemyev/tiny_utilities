set -euo pipefail
umask 077
install -d -m 755 /etc/archinstaller-tls
if [ ! -f /etc/archinstaller-tls/ca.key ] || [ ! -f /etc/archinstaller-tls/ca.crt ]; then
    rm -f /etc/archinstaller-tls/ca.key /etc/archinstaller-tls/ca.crt
    openssl genrsa -out /etc/archinstaller-tls/ca.key 4096
    openssl req -x509 -new -key /etc/archinstaller-tls/ca.key -sha256 -days 3650 \
        -subj "/CN=archinstaller local CA $(hostname)" \
        -addext "basicConstraints=critical,CA:TRUE" \
        -addext "keyUsage=critical,keyCertSign,cRLSign" \
        -addext "subjectKeyIdentifier=hash" \
        -out /etc/archinstaller-tls/ca.crt
fi
openssl genrsa -out /etc/archinstaller-tls/server.key 2048
openssl req -new -key /etc/archinstaller-tls/server.key \
    -subj "/CN=$(hostname)" -out /etc/archinstaller-tls/server.csr
SAN="DNS:$(hostname),DNS:$(hostname).local,DNS:localhost,IP:127.0.0.1"
for ip in $(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1); do
    SAN="$SAN,IP:$ip"
done
printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n' "$SAN" > /etc/archinstaller-tls/server.ext
openssl x509 -req -in /etc/archinstaller-tls/server.csr \
    -CA /etc/archinstaller-tls/ca.crt -CAkey /etc/archinstaller-tls/ca.key \
    -CAserial /etc/archinstaller-tls/ca.srl -CAcreateserial \
    -days 825 -sha256 -extfile /etc/archinstaller-tls/server.ext \
    -out /etc/archinstaller-tls/server.crt
chmod 600 /etc/archinstaller-tls/ca.key /etc/archinstaller-tls/server.key
chmod 644 /etc/archinstaller-tls/ca.crt /etc/archinstaller-tls/server.crt /etc/archinstaller-tls/server.ext
install -m 644 /etc/archinstaller-tls/ca.crt \
    "/etc/ca-certificates/trust-source/anchors/archinstaller-$(hostname)-ca.crt"
update-ca-trust
