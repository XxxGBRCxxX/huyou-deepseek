// 同时抓 SSL_write 与 SSL_read，用于还原一条完整 h2 连接的请求/响应头
// 输出：{dir:'out'|'in', p:<SSL*>, off:<累计偏移>, n:<长度>, hex:<全量字节>}
var w = Module.findExportByName('libssl.so', 'SSL_write');
var r = Module.findExportByName('libssl.so', 'SSL_read');
var oo = {}, oi = {};

function hexOf(buf, len) {
    var data = Memory.readByteArray(buf, len);
    var bytes = new Uint8Array(data);
    var s = '';
    for (var i = 0; i < bytes.length; i++) s += ('0' + bytes[i].toString(16)).slice(-2);
    return s;
}

if (w === null) send({ miss: 'SSL_write' });
else Interceptor.attach(w, {
    onEnter: function (a) {
        try {
            var len = a[2].toInt32();
            if (len <= 0 || len > 200000) return;
            var k = String(a[0]);
            var off = oo[k] || 0; oo[k] = off + len;
            send({ dir: 'out', p: k, off: off, n: len, hex: hexOf(a[1], len) });
        } catch (e) { }
    }
});

if (r === null) send({ miss: 'SSL_read' });
else Interceptor.attach(r, {
    onEnter: function (a) { this.k = String(a[0]); this.buf = a[1]; },
    onLeave: function (ret) {
        try {
            var n = ret.toInt32();
            if (n <= 0) return;
            var k = this.k;
            var off = oi[k] || 0; oi[k] = off + n;
            send({ dir: 'in', p: k, off: off, n: n, hex: hexOf(this.buf, Math.min(n, 200000)) });
        } catch (e) { }
    }
});

send({ ready: 'both' });
