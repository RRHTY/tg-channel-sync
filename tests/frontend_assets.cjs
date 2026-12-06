// 测试按页面实际加载顺序拼接功能脚本，避免重构后继续只测试旧入口文件。
const fs = require('node:fs');
function read(file) {
  const prefix = file === 'static/app.js' ? 'static/components/' : file === 'static/app-methods.js' ? 'static/methods/' : null;
  const paths = prefix ? [...fs.readFileSync('static/index.html', 'utf8').matchAll(/<script src="\/(static\/[^"?]+)(?:\?[^" ]+)?"><\/script>/g)].map(match => match[1]).filter(path => path.startsWith(prefix)) : [];
  if (file === 'static/ui-components.js') paths.push('static/help-hint.js');
  return [...paths, file].map(path => fs.readFileSync(path, 'utf8')).join('\n');
}
module.exports = {read};
