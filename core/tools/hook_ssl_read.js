// 抓服务端回包（明文）：hook libssl.so 的 SSL_read
// onEnter 记录 SSL* 与 buffer 指针；onLeave 按返回值读取实际字节
var addr = Module.findExportByName('libssl.so', 'SSL_read');
var pending = {};

if (addr === null) {
    send({ miss: 'SSL_read' });
} else {
    Interceptor.attach(addr, {
        onEnter: function (args) {
            this.key = String(args[0]);
            this.buf = args[1];
        },
        onLeave: function (ret) {
            try {
                var n = ret.toInt32();
                if (n <= 0) return;
                var data = Memory.readByteArray(this.buf, Math.min(n, 200000));
                var bytes = new Uint8Array(data);
                var hex = '';
                for (var i = 0; i < bytes.length; i++) {
                    hex += ('0' + bytes[i].toString(16)).slice(-2);
                }
                send({ dir: 'in', p: this.key, n: n, hex: hex });
            } catch (e) { }
        }
    });
    send({ hooked: 'ssl_read' });
}
