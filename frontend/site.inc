root /usr/share/nginx/html;
index index.html;

# Docker's own DNS, looked up per request, so a recreated backend is found again.
resolver 127.0.0.11 valid=10s;
set $backend_host backend;

location / {
    try_files $uri $uri/ /index.html;
}

location /api/ {
    proxy_pass http://$backend_host:8000;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $http_x_forwarded_proto;
    proxy_set_header Authorization "";
    proxy_read_timeout 3600s;
}
