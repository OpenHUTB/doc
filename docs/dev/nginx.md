# 文档服务

Ubuntu 24.04

```shell
# Ubuntu
sudo apt-get install libpcre3 libpcre3-dev
sudo apt-get install zlib1g-dev

# Ubuntu 24.04 
wget http://nginx.org/download/nginx-1.24.0.tar.gz
# wget http://nginx.org/download/nginx-1.7.9.tar.gz
tar zxvf nginx-1.24.0.tar.gz
cd nginx-1.24.0

./configure \
  --with-http_ssl_module \
  --with-http_stub_status_module \
  --prefix=/home/yxkj/open/nginx-1.24.0
make -j8 && make install
```

Q: error: this statement may fall through [-Werror=implicit-fallthrough=]

A: (make CFLAGS='-Wno-implicit-fallthrough')

```shell
cd nginx-1.24.0
# 查看端口是否被占用
netstat -apn | grep 17000
# 如果看到 configure arguments: --with-http_ssl_module --with-http_stub_status_module 说明配置成功
./sbin/nginx -V
vi ./conf/nginx.conf
```

注意：仅列出修改的内容
```conf
worker_processes  auto;

http {
    client_max_body_size 6m;

    server {
        # listen       17000;
        listen       80;

        server_name  open.hutb.edu.cn;

        ssl_certificate      /home/yxkj/open/nginx-1.24.0/conf/private.crt;
        ssl_certificate_key  /home/yxkj/open/nginx-1.24.0/conf/private.key;
        ssl_protocols TLSv1.2;

        location / {
            # 指向你 mkdocs build 生成的 site 目录
            proxy_pass http://127.0.0.1:18000;
            root /home/yxkj/open/doc/site/;
            index index.html;
        }
    }


    server {
        # SSL 默认访问端口号为 443
        listen 443 ssl;
        # 请填写绑定证书的域名
        server_name open.hutb.edu.cn;
        # 填写证书文件的相对路径或绝对路径
        ssl_certificate  /home/yxkj/open/nginx-1.24.0/conf/fullchain.pem;
        # 填写私钥文件的相对路径或绝对路径
        ssl_certificate_key /home/yxkj/open/nginx-1.24.0/conf/private.key;
        ssl_session_timeout 5m;
        # 按照以下套件配置，配置加密套件，写法遵循 openssl 标准。
        ssl_ciphers    ECDHE-RSA-AES128-GCM-SHA256:ECDHE:ECDH:AES:HIGH:!NULL:!aNULL:!MD5:!ADH:!RC4;
        # 请按照以下协议配置
        ssl_protocols TLSv1.2 TLSv1.3;
        ssl_prefer_server_ciphers on;

        location / {
            # 指向你 mkdocs build 生成的 site 目录
            proxy_pass http://127.0.0.1:18000;
            root /home/yxkj/open/doc/site/;
            index index.html;
        }

    }

}
```

```shell
# 检查语法
./sbin/nginx -t
# 启动服务
./sbin/nginx
# 重启服务
./sbin/nginx -s reload
# 停止服务
./sbin/nginx -s stop
```



### 设置开机机器

创建 /etc/systemd/system/nginx.service 文件，内容为：
```
[Unit]
Description=A high performance web server and a reverse proxy server
After=syslog.target network.target remote-fs.target nss-lookup.target

[Service]
Type=forking
PIDFile=/home/yxkj/open/nginx-1.24.0/logs/nginx.pid
ExecStartPre=/home/yxkj/open/nginx-1.24.0/sbin/nginx -t
ExecStart=/home/yxkj/open/nginx-1.24.0/sbin/nginx -c /home/yxkj/open/nginx-1.24.0/conf/nginx.conf
ExecReload=/home/yxkj/open/nginx-1.24.0/sbin/nginx -s reload
ExecStop=-/sbin/start-stop-daemon --quiet --stop --retry QUIT/5 --pidfile /home/yxkj/open/nginx-1.24.0/logs/nginx.pid
TimeoutStopSec=5
KillMode=mixed

[Install]
WantedBy=multi-user.target
```

设置权限：
```shell
chmod 777 /etc/systemd/system/nginx.service
```

设置开机自启
```shell
# 先执行配置重新加载命令
sudo systemctl daemon-reload
 
# nginx添加到开机自启
sudo systemctl enable nginx.service
```

其他命令：
```shell
# 取消开机自启
sudo systemctl disable nginx

# 查看所有开机启动项
sudo systemctl list-unit-files
# 启动状态	含义
# inactive 服务关闭
# disable 服务开机不启动
# enabled 服务开机启动
# static 服务开机启动项被管理
# failed 服务配置错误
```


## 自签名 https 证书

（下面的仅供尝试）未配置之前访问  http://172.21.200.11:17000/ 后，按 F12 -> Security 显示 This page isn’t secure

```shell
openssl genrsa -des3 -out server.pass.key 2048
# 1. 生成密钥（key 文件），生成 server.pass.key
# -genra 生成RSA私钥 
# -des3 des3算法 
# -out server.key 生成的私钥文件名 
# -2048 私钥长度
# 输入一个4位以上的密码：aA.1

# 2. 去除私钥中的密码，生成 server.key
openssl rsa -in server.pass.key -out server.key

# 3. 生成 CSR（整数签名请求）文件：server.csr
# -req 生成证书签名请求 
# -new 新生成 
# -key 私钥文件 
# -out 生成的CSR文件 
# -subj 生成CSR证书的参数
openssl req -new -key server.key -out server.csr -subj "/C=CN/ST=Shanghai/L=Shanghai/O=cetc/OU=cetc/CN=snake.com"

# 4. 生成自签名 SSL 证书，生成 server.crt
# -days 证书有效期
openssl x509 -req -days 365 -in server.csr -signkey server.key -out server.crt

# 5. 将 server.crt 和 server.key 拷贝到 nginx 配置文件根目录下
cp server.crt server.key /home/yxkj/open/nginx-1.24.0/conf/

```

启动
```shell
sudo vi /etc/hosts
# 添加 
# 127.0.0.1 openhutb.com
# 测试
ping openhutb.com
curl http://openhutb.com:17000
```


## 配置 https

```conf
    server {
        # SSL 默认访问端口号为 443
        listen 443 ssl;
        # 请填写绑定证书的域名
        server_name openhutb.com;
        # 填写证书文件的相对路径或绝对路径
        ssl_certificate  server.crt;
        # 填写私钥文件的相对路径或绝对路径
        ssl_certificate_key server.key;
        ssl_session_timeout 5m;
        # 按照以下套件配置，配置加密套件，写法遵循 openssl 标准。
        ssl_ciphers    ECDHE-RSA-AES128-GCM-SHA256:ECDHE:ECDH:AES:HIGH:!NULL:!aNULL:!MD5:!ADH:!RC4;
        # 请按照以下协议配置
        ssl_protocols TLSv1.2 TLSv1.3;
        ssl_prefer_server_ciphers on;
    }
```

```shell
# 问题：nginx: [emerg] bind() to 0.0.0.0:443 failed (13: Permission denied)
# 原因：默认只允许 root 用户绑定 1024 以下的所有特权端口
# 解决：赋予 nginx 文件绑定低端口的能力
sudo setcap 'cap_net_bind_service=+ep' ./nginx

sudo ufw allow 443/tcp
sudo ufw reload
sudo ufw status
# 测试
curl http://openhutb.com:17000
curl https://openhutb.com:17000
# curl: (35) OpenSSL/3.0.13: error:0A00010B:SSL routines::wrong version number
```




## 其他

nginx出现 “414 request-uri too large”
nginx.conf修改http {
client_header_buffer_size 1m;  
large_client_header_buffers 4 1m; 


编译好的安装包
https://pkgs.org/download/nginx

## 参考

* [自签名 https 证书生成并配置 nginx](https://juejin.cn/post/7418075685765447717)
* [腾讯的签名方法](https://console.cloud.tencent.com/ssl/dsc/detail?id=cxU9b4tF)
* [ubuntu安装nginx（开机自启）两种安装方式](https://blog.csdn.net/zhimi520/article/details/140837856)
