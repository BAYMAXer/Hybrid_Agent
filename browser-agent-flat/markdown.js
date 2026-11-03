/* Safe Markdown subset. All model output becomes DOM nodes, never HTML. */
(() => {
  'use strict';
  function inline(parent, source, depth = 0) {
    const text = String(source);
    if (depth > 5) { parent.append(document.createTextNode(text)); return; }
    const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|\[[^\]\n]+\]\([^\s)]+\))/g;
    let cursor = 0;
    for (const match of text.matchAll(pattern)) {
      parent.append(document.createTextNode(text.slice(cursor, match.index)));
      const token = match[0];
      if (token.startsWith('`')) { const code=document.createElement('code');code.textContent=token.slice(1,-1);parent.append(code); }
      else if (token.startsWith('[')) {
        const parts = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(token);
        let url; try { url=new URL(parts[2]); } catch {}
        if (url && ['http:','https:'].includes(url.protocol) && !url.username && !url.password && text[match.index-1] !== '!') {
          const link=document.createElement('a');link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';link.referrerPolicy='no-referrer';inline(link,parts[1],depth+1);parent.append(link);
        } else parent.append(document.createTextNode(token));
      } else {
        const strong=token.startsWith('**')||token.startsWith('__');const node=document.createElement(strong?'strong':'em');inline(node,token.slice(strong?2:1,strong?-2:-1),depth+1);parent.append(node);
      }
      cursor = match.index + token.length;
    }
    parent.append(document.createTextNode(text.slice(cursor)));
  }
  function render(source) {
    const fragment=document.createDocumentFragment();
    const lines=String(source??'').slice(0,100000).replace(/\r\n?/g,'\n').split('\n');
    let i=0;
    while(i<lines.length) {
      const line=lines[i];
      if(!line.trim()){i++;continue;}
      const fence=/^\s*```([\w+-]*)\s*$/.exec(line);
      if(fence){const pre=document.createElement('pre');const code=document.createElement('code');let block=[];i++;while(i<lines.length&&!/^\s*```\s*$/.test(lines[i]))block.push(lines[i++]);if(i<lines.length)i++;if(fence[1]){const label=document.createElement('span');label.className='code-language';label.textContent=fence[1];pre.append(label);}code.textContent=block.join('\n');pre.append(code);fragment.append(pre);continue;}
      const heading=/^(#{1,4})\s+(.+)$/.exec(line);
      if(heading){const node=document.createElement('h'+heading[1].length);inline(node,heading[2]);fragment.append(node);i++;continue;}
      if(/^\s*(?:---+|\*\*\*+)\s*$/.test(line)){fragment.append(document.createElement('hr'));i++;continue;}
      if(/^\s*>\s?/.test(line)){const node=document.createElement('blockquote');const values=[];while(i<lines.length&&/^\s*>\s?/.test(lines[i]))values.push(lines[i++].replace(/^\s*>\s?/,''));inline(node,values.join('\n'));fragment.append(node);continue;}
      const list=/^\s*(?:([-*+])|(\d+)\.)\s+(.+)$/.exec(line);
      if(list){const ordered=Boolean(list[2]);const node=document.createElement(ordered?'ol':'ul');let item;while(i<lines.length&&(item=/^\s*(?:([-*+])|(\d+)\.)\s+(.+)$/.exec(lines[i]))&&Boolean(item[2])===ordered){const li=document.createElement('li');inline(li,item[3]);node.append(li);i++;}fragment.append(node);continue;}
      const paragraph=document.createElement('p');const values=[];
      while(i<lines.length&&lines[i].trim()){if(values.length&&/^(?:#{1,4}\s|\s*```|\s*>|\s*[-*+]\s|\s*\d+\.\s)/.test(lines[i]))break;values.push(lines[i++]);}
      values.forEach((value,index)=>{if(index)paragraph.append(document.createElement('br'));inline(paragraph,value);});fragment.append(paragraph);
    }
    return fragment;
  }
  globalThis.BrowserAgentMarkdown={render};
})();
