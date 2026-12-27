'use strict';
'require view';
'require fs';
'require uci';
'require ui';

async function service(action) {
	const result = await fs.exec('/etc/init.d/ttyd', [action]);
	if (action === 'running' || action === 'enabled')
		return result.code === 0;
	if (result.code !== 0)
		throw new Error('ttyd ' + action + ' 失败');
}

async function changeState(enable) {
	if (enable) {
		if (!window.confirm('开启局域网终端并设为开机自启？默认 HTTP 不加密，请仅在可信局域网使用。'))
			return false;
		await service('enable');
		try {
			await service('start');
		} catch (error) {
			await service('disable');
			throw error;
		}
	} else {
		try {
			await service('disable');
		} finally {
			await service('stop');
		}
	}
	return true;
}

return view.extend({
	load: function() {
		return Promise.all([service('running'), service('enabled'), uci.load('ttyd')]);
	},
	render: function(data) {
		const running = data[0], enabled = data[1];
		const content = E('div');
		function button(label, enable) {
			return E('button', {
				'type': 'button', 'class': 'btn cbi-button ' + (enable ? 'cbi-button-apply' : 'cbi-button-negative'),
				'click': async function() {
					this.disabled = true;
					try {
						if (await changeState(enable))
							window.location.reload();
					} catch (error) {
						ui.addNotification(null, E('p', {}, error.message));
					} finally {
						this.disabled = false;
					}
				}
			}, label);
		}
		content.appendChild(E('p', {}, (running ? '终端运行中' : '终端已停止') +
			(enabled ? '，已设置开机自启' : '，未设置开机自启')));
		if (!running || !enabled)
			content.appendChild(button('开启终端并设为自启', true));
		if (running || enabled)
			content.appendChild(button('关闭终端并取消自启', false));
		if (!running) {
			if (enabled)
				content.appendChild(E('p', {}, '请检查 LAN 状态、终端实例和系统日志。'));
			return content;
		}

		const option = key => uci.get_first('ttyd', 'ttyd', key);
		const port = option('port') || '7681';
		if (port === '0')
			return [content, E('p', {}, '请在终端配置中指定固定端口。')];
		const url = option('url_override') || ((option('ssl') === '1' ? 'https' : 'http') +
			'://' + window.location.hostname + ':' + port);
		const target = new URL(url, window.location.href);
		if (target.protocol !== 'https:' && target.protocol !== 'http:')
			return [content, E('p', {}, '请检查终端地址。')];
		if (window.location.protocol === 'https:' && target.protocol === 'http:') {
			content.appendChild(E('p', {}, '当前终端使用 HTTP，无法嵌入 HTTPS 管理页。仅在可信局域网中打开。'));
			content.appendChild(E('a', { href: target.href, target: '_blank', rel: 'noopener noreferrer' }, '单独打开终端'));
		} else {
			content.appendChild(E('iframe', { src: target.href, style: 'width:100%;min-height:500px;border:none;resize:vertical' }));
		}
		return content;
	},
	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
