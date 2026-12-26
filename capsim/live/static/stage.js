// Сцена на WebGL2: материалы, тени, свет по времени суток. О жителях и правилах мира ничего не знает.
// Координаты: x вправо, z на зрителя (это y карты), y вверх. Один квартал — единица.
function makeStage(canvas, {step, road, size, middle}) {
  const gl = canvas.getContext('webgl2', {antialias: false, alpha: false, powerPreference: 'high-performance'});
  if (!gl || !gl.getExtension('EXT_color_buffer_float')) return null;
  gl.getExtension('OES_texture_float_linear');

  // --- матрицы ---
  const sub = (a, b) => a.map((v, i) => v - b[i]), dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const unit = a => { const l = Math.hypot(...a); return a.map(v => v / l); };
  const mul = (a, b) => { const o = new Float32Array(16); for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k]; return o; };
  function look(eye, to, up = [0, 1, 0]) {
    const f = unit(sub(eye, to)), s = unit(cross(up, f)), u = cross(f, s);
    return new Float32Array([s[0], u[0], f[0], 0, s[1], u[1], f[1], 0, s[2], u[2], f[2], 0, -dot(s, eye), -dot(u, eye), -dot(f, eye), 1]);
  }
  const lens = (fov, aspect, n, f) => { const t = 1 / Math.tan(fov / 2); return new Float32Array([t / aspect, 0, 0, 0, 0, t, 0, 0, 0, 0, (f + n) / (n - f), -1, 0, 0, 2 * f * n / (n - f), 0]); };
  const ortho = (r, n, f) => new Float32Array([1 / r, 0, 0, 0, 0, 1 / r, 0, 0, 0, 0, -2 / (f - n), 0, 0, 0, -(f + n) / (f - n), 1]);

  // --- шейдеры ---
  function program(vertex, fragment) {
    const p = gl.createProgram();
    for (const [type, text] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
      const s = gl.createShader(type);
      gl.shaderSource(s, '#version 300 es\nprecision highp float;precision highp sampler2DShadow;\n' + text); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      gl.attachShader(p, s);
    }
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    const u = {};
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) { const n = gl.getActiveUniform(p, i).name.replace('[0]', ''); u[n] = gl.getUniformLocation(p, n); }
    return {p, u};
  }
  const PLACE = `
layout(location=0) in vec3 aPos; layout(location=1) in vec3 aNormal;
layout(location=2) in vec3 iPos; layout(location=3) in vec3 iSize; layout(location=4) in vec3 iColor; layout(location=5) in vec4 iMat;
vec3 turn(vec3 v){float c=cos(iMat.w),s=sin(iMat.w);return vec3(c*v.x+s*v.z,v.y,-s*v.x+c*v.z);}
vec3 world(){return iPos+turn(aPos*iSize);}`;
  const NOISE = `
float hash(vec2 p){vec3 q=fract(vec3(p.xyx)*.1031);q+=dot(q,q.yzx+33.33);return fract((q.x+q.y)*q.z);}
float noise(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+vec2(1,1)),f.x),f.y);}`;
  const solid = program(PLACE + `
uniform mat4 uView,uSun; out vec3 vWorld,vLocal,vNormal,vSide,vColor,vSize; out vec4 vShade; flat out vec4 vMat;
void main(){vec3 w=world();vWorld=w;vLocal=aPos*iSize;vSide=aNormal;vNormal=turn(normalize(aNormal/iSize));vColor=iColor;vSize=iSize;vMat=iMat;vShade=uSun*vec4(w,1);gl_Position=uView*vec4(w,1);}`, `
in vec3 vWorld,vLocal,vNormal,vSide,vColor,vSize; in vec4 vShade; flat in vec4 vMat; out vec4 frag;
uniform vec3 uEye,uSunDir,uSunColor,uZenith,uHorizon,uCenter; uniform float uNight,uWet,uTime,uStep,uRoad,uSize,uHaze; uniform float uLit[26]; uniform sampler2DShadow uShadow;` + NOISE + `
float shadow(vec3 n){
  vec3 p=vShade.xyz*.5+.5; if(p.x<0.||p.y<0.||p.x>1.||p.y>1.||p.z>1.)return 1.;
  float bias=.0009+.0022*(1.-max(dot(n,uSunDir),0.)),a=hash(gl_FragCoord.xy)*6.283,s=0.;
  for(int i=0;i<12;i++){float r=sqrt((float(i)+.5)/12.),t=float(i)*2.4+a;s+=texture(uShadow,vec3(p.xy+vec2(cos(t),sin(t))*r*.0014,p.z-bias));}
  vec2 e=smoothstep(vec2(.5),vec2(.44),abs(p.xy-.5));return mix(1.,s/12.,e.x*e.y);}
float band(float v,float a,float b){float w=max(fwidth(v),1e-4);return smoothstep(a-w,a+w,v)-smoothstep(b-w,b+w,v);}
vec3 sky(vec3 d){return mix(uHorizon,uZenith,smoothstep(-.02,.6,d.y));}
void main(){
  int kind=int(vMat.x+.5); vec3 n=normalize(vNormal),view=normalize(uEye-vWorld),base=pow(vColor,vec3(2.2)),glow=vec3(0); float gloss=0.,rough=.9;
  float far=length(vWorld.xz-uCenter.xz),lit=uLit[int(vMat.z+.5)];
  bool wall=abs(vSide.y)<.5;
  float grime=noise(vWorld.xz*9.+vWorld.y*5.)*.6+noise(vWorld.xz*37.+vWorld.y*23.)*.4;
  base*=.86+.28*grime;
  if(kind==1||kind==2||kind==3){
    if(wall){
      bool alongX=abs(vSide.z)>.5; float u=alongX?vLocal.x+vSize.x*.5:vLocal.z+vSize.z*.5,span=alongX?vSize.x:vSize.z,v=vLocal.y;
      float storey=kind==3?vSize.y:.0767,cols=max(1.,floor(span/(kind==2?.034:kind==3?.1:.056)));
      vec2 cell=vec2(u/span*cols,v/storey),id=floor(cell),f=fract(cell);
      vec2 a=kind==2?vec2(.05,.1):kind==3?vec2(.05,.12):vec2(.27,.24),b=kind==2?vec2(.93,.95):kind==3?vec2(.95,.72):vec2(.73,.8);
      float glass=band(f.x,a.x,b.x)*band(f.y,a.y,b.y);
      if(v>vSize.y-(kind==3?.0:.03)||(kind==1&&v<.02))glass=0.;
      float r=hash(id+vMat.y*17.+(alongX?0.:91.)),on=step(r,lit*(kind==2?.55:1.))*smoothstep(.12,.55,uNight);
      base*=1.-.16*band(f.y,.0,.07)*(kind==1?1.:0.); base*=1.-.3*exp(-v*9.);
      vec3 warm=mix(vec3(1.,.55,.22),vec3(1.,.8,.52),hash(id.yx+vMat.y)); if(kind==2)warm=mix(vec3(1.,.82,.58),vec3(.75,.88,1.),hash(id+7.)*.6);
      vec3 room=mix(vec3(.012,.016,.02),vec3(.05,.055,.06),hash(id+3.));
      base=mix(base,room,glass); gloss=mix(gloss,1.,glass); rough=mix(rough,.08,glass);
      glow+=warm*glass*on*(.5+.9*hash(id+11.))*(kind==3?1.5:kind==2?.42:1.15)*(.7+.3*f.y);
      if(kind==2)n=normalize(n+(vec3(hash(id),hash(id+5.),hash(id+9.))-.5)*.05*glass);
    }else base=mix(base,vec3(.13,.13,.13),.55)*(.8+.3*noise(vWorld.xz*60.));
  }else if(kind==4){ // черепица и кровля
    base*=.72+.4*band(fract(vWorld.y*34.),.12,1.); 
  }else if(kind==5){ // листва и трава
    float leaf=noise(vWorld.xz*46.+vWorld.y*31.); base*=.3+.75*leaf; n=normalize(n+(vec3(noise(vWorld.xz*70.),noise(vWorld.zy*70.),noise(vWorld.xy*70.))-.5)*.9);
  }else if(kind==6){ // вода
    n=normalize(vec3((noise(vWorld.xz*28.+uTime*.7)-.5)*.13,1.,(noise(vWorld.zx*31.-uTime*.6)-.5)*.13)); base=vec3(.015,.035,.04); gloss=1.; rough=.05;
  }else if(kind==7){glow=base*(.08+3.4*uNight);base*=.4;}
  else if(kind==8){ // земля: дороги, тротуары, разметка
    vec2 g=mod(vWorld.xz,uStep),line=mod(vWorld.xz+uStep-uRoad*.5,uStep); 
    vec2 dl=min(line,uStep-line); bool roadX=g.x<uRoad,roadZ=g.y<uRoad,onRoad=roadX||roadZ;
    float fine=noise(vWorld.xz*80.);
    if(onRoad){
      base=vec3(.045,.047,.05)*(.75+.35*noise(vWorld.xz*7.)+.25*fine); gloss=.12+uWet*.75; rough=mix(.75,.13,uWet*(.5+.5*noise(vWorld.xz*5.)));
      float mark=0.; if(roadX!=roadZ){float across=roadX?dl.x:dl.y,run=roadX?vWorld.z:vWorld.x; mark=(1.-smoothstep(.004,.004+fwidth(across)*1.2,across))*band(fract(run*4.5),.2,.65);
        float cz=roadX?g.y-uRoad:g.x-uRoad,side=roadX?g.x:g.y; float d=min(cz,1.-cz); if(d>.02&&d<.09)mark=max(mark,band(fract(side*19.),.2,.62));}
      base=mix(base,vec3(.5),mark*.75);
    }else{vec2 q=g-uRoad,e=min(q,1.-q);float edge=min(e.x,e.y);vec2 tile=abs(fract(vWorld.xz*22.)-.5);
      base=vec3(.2,.195,.185)*(.85+.25*fine)*(1.-.18*step(.46,max(tile.x,tile.y))); if(edge<.014)base*=1.35; gloss=.05+uWet*.45; rough=mix(.85,.25,uWet);}
    // Пятна света от фонарей: по два на квартал вдоль улицы
    vec2 lamp=vec2(uRoad+.03,mod(g.y-uRoad*.5,uStep*.5)-uStep*.25); vec2 l2=vec2(mod(g.x-uRoad*.5,uStep*.5)-uStep*.25,g.y-uRoad-.03);
    float pool=exp(-dot(vec2(g.x-lamp.x,lamp.y),vec2(g.x-lamp.x,lamp.y))*26.)+exp(-dot(l2,l2)*26.);
    glow+=(base+.02)*vec3(1.,.62,.3)*pool*5.*uNight;
  }else if(kind==9){glow=base*.5*uNight;rough=.8;}
  else if(kind==10){gloss=.8;rough=.2;}
  float sun=max(dot(n,uSunDir),0.); if(kind==5)sun=sun*.7+.3*max(dot(-n,uSunDir),0.)*.6+.08;
  float lightIn=sun>0.?shadow(n):0.;
  vec3 ground=uHorizon*.22+uSunColor*.035;
  vec3 ambient=mix(ground,mix(uHorizon,uZenith,.6),n.y*.5+.5)*.8;
  vec3 color=base*(uSunColor*sun*lightIn+ambient*(kind==8?.85:1.));
  if(wall)color+=base*vec3(1.,.62,.3)*uNight*.1*exp(-vWorld.y*3.);
  vec3 h=normalize(view+uSunDir); float f=.04+.96*pow(1.-max(dot(n,view),0.),5.),power=2./(rough*rough+.002);
  color+=gloss*f*sky(reflect(-view,n))*(kind==8?.8:1.4); color+=gloss*uSunColor*lightIn*pow(max(dot(n,h),0.),power)*(power+8.)*.004*step(0.,sun);
  color+=glow;
  float fog=1.-exp(-max(far-uSize*.68,0.)*uHaze); fog=clamp(fog*exp(-max(vWorld.y,0.)*.12),0.,1.);
  frag=vec4(mix(color,uHorizon*mix(1.,.8,uNight),fog),1);
}`);
  const depthOnly = program(PLACE + `uniform mat4 uSun; void main(){gl_Position=uSun*vec4(world(),1);}`, 'void main(){}');
  const QUAD = 'out vec2 uv; void main(){vec2 p=vec2(gl_VertexID%2,gl_VertexID/2)*2.; uv=p; gl_Position=vec4(p*2.-1.,0,1);}';
  const skyDome = program(QUAD, `in vec2 uv; out vec4 frag; uniform vec3 uZenith,uHorizon; uniform float uTilt;
void main(){frag=vec4(mix(uHorizon,uZenith,smoothstep(0.,1.1,uv.y-uTilt)),1);}`);
  const occlusion = program(QUAD, `in vec2 uv; out vec4 frag; uniform sampler2D uDepth; uniform vec2 uPixel; uniform float uNear,uFar,uScale;` + NOISE + `
float dist(vec2 p){float z=texture(uDepth,p).r*2.-1.;return 2.*uNear*uFar/(uFar+uNear-z*(uFar-uNear));}
void main(){float d=dist(uv),o=0.,a=hash(floor(gl_FragCoord.xy))*6.283; if(d>uFar*.9){frag=vec4(1);return;}
  float dx=dist(uv+vec2(uPixel.x,0))-d,ex=d-dist(uv-vec2(uPixel.x,0)),dy=dist(uv+vec2(0,uPixel.y))-d,ey=d-dist(uv-vec2(0,uPixel.y));
  vec2 slope=vec2(abs(dx)<abs(ex)?dx:ex,abs(dy)<abs(ey)?dy:ey);
  for(int i=0;i<16;i++){float r=(float(i)+.6)/16.,t=float(i)*2.4+a;vec2 s=vec2(cos(t),sin(t))*r*uScale/d; float diff=d+dot(slope,s)-dist(uv+s*uPixel);
    o+=smoothstep(.006,.05,diff)*smoothstep(.55,.12,diff);}
  frag=vec4(1.-o/16.*1.05);}`);
  const blur = program(QUAD, `in vec2 uv; out vec4 frag; uniform sampler2D uImage; uniform vec2 uDir; uniform float uCut;
void main(){vec4 s=vec4(0);float w[5]=float[](.227,.195,.122,.054,.016);for(int i=-4;i<=4;i++){vec4 c=texture(uImage,uv+uDir*float(i));c=min(c,vec4(12));if(uCut>0.)c*=smoothstep(uCut,uCut*2.2,max(c.r,max(c.g,c.b)));s+=c*w[abs(i)];}frag=s;}`);
  const finish = program(QUAD, `in vec2 uv; out vec4 frag; uniform sampler2D uImage,uShade,uGlow; uniform float uExposure,uNight;` + NOISE + `
vec3 film(vec3 x){return clamp(x*(2.51*x+.03)/(x*(2.43*x+.59)+.14),0.,1.);}
void main(){vec3 c=texture(uImage,uv).rgb*mix(1.,texture(uShade,uv).r,.95)+texture(uGlow,uv).rgb*mix(.12,.55,uNight);
  c=film(c*uExposure); c=mix(vec3(dot(c,vec3(.3,.59,.11))),c,.86); c=mix(c,c*c*(3.-2.*c),.35); vec2 q=uv-.5; c*=1.-dot(q,q)*.28; c=pow(c,vec3(1./2.2))+(hash(gl_FragCoord.xy)-.5)/255.; frag=vec4(c,1);}`);

  // --- формы: основание в y=0, размер 1 ---
  const SHAPES = {};
  function shape(name, triangles) { // [[p,p,p],[n,n,n]]
    const data = triangles.flatMap(([ps, ns]) => ps.flatMap((p, i) => [...p, ...ns[i]]));
    SHAPES[name] = {data: new Float32Array(data), count: triangles.length * 3};
  }
  const face = (...ps) => { const n = unit(cross(sub(ps[1], ps[0]), sub(ps[2], ps[0]))); const t = [[[ps[0], ps[1], ps[2]], [n, n, n]]]; if (ps[3]) t.push([[ps[0], ps[2], ps[3]], [n, n, n]]); return t; };
  const l = -.5, r = .5;
  shape('box', [...face([l, 0, r], [r, 0, r], [r, 1, r], [l, 1, r]), ...face([r, 0, l], [l, 0, l], [l, 1, l], [r, 1, l]), ...face([r, 0, r], [r, 0, l], [r, 1, l], [r, 1, r]), ...face([l, 0, l], [l, 0, r], [l, 1, r], [l, 1, l]), ...face([l, 1, r], [r, 1, r], [r, 1, l], [l, 1, l])]);
  shape('roof', [...face([l, 0, r], [r, 0, r], [r, 1, 0], [l, 1, 0]), ...face([r, 0, l], [l, 0, l], [l, 1, 0], [r, 1, 0]), ...face([r, 0, r], [r, 0, l], [r, 1, 0]), ...face([l, 0, l], [l, 0, r], [l, 1, 0])]);
  const ring = (k, n) => [Math.cos(k / n * 6.28319) / 2, Math.sin(k / n * 6.28319) / 2];
  const N = 24;
  shape('tube', Array.from({length: N}, (_, k) => { const [a, b] = ring(k, N), [c, d] = ring(k + 1, N), m = unit([a, 0, b]), o = unit([c, 0, d]);
    return [[[[a, 0, b], [a, 1, b], [c, 1, d]], [m, m, o]], [[[a, 0, b], [c, 1, d], [c, 0, d]], [m, o, o]], [[[0, 1, 0], [c, 1, d], [a, 1, b]], [[0, 1, 0], [0, 1, 0], [0, 1, 0]]]]; }).flat());
  const globe = (a, b) => { const p = a / 8 * Math.PI, t = b / 12 * 6.28319; return [Math.sin(p) * Math.cos(t), Math.cos(p), Math.sin(p) * Math.sin(t)]; };
  shape('ball', Array.from({length: 96}, (_, i) => { const a = Math.floor(i / 12), b = i % 12, q = [globe(a, b), globe(a + 1, b), globe(a + 1, b + 1), globe(a, b + 1)], at = v => [v[0] / 2, v[1] / 2 + .5, v[2] / 2];
    return [[[at(q[0]), at(q[2]), at(q[1])], [q[0], q[2], q[1]]], [[at(q[0]), at(q[3]), at(q[2])], [q[0], q[3], q[2]]]]; }).flat());

  const FLOATS = 13;
  function batch(name) {
    const vao = gl.createVertexArray(), mesh = gl.createBuffer(), items = gl.createBuffer();
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, mesh); gl.bufferData(gl.ARRAY_BUFFER, SHAPES[name].data, gl.STATIC_DRAW);
    for (const [i, o] of [[0, 0], [1, 12]]) { gl.enableVertexAttribArray(i); gl.vertexAttribPointer(i, 3, gl.FLOAT, false, 24, o); }
    gl.bindBuffer(gl.ARRAY_BUFFER, items);
    for (const [i, n, o] of [[2, 3, 0], [3, 3, 12], [4, 3, 24], [5, 4, 36]]) { gl.enableVertexAttribArray(i); gl.vertexAttribPointer(i, n, gl.FLOAT, false, FLOATS * 4, o); gl.vertexAttribDivisor(i, 1); }
    return {vao, items, count: 0, vertices: SHAPES[name].count};
  }
  const tone = {}, rgb = c => tone[c] ??= [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16) / 255);
  class Pile {
    constructor() { this.lists = {}; this.batches = {}; }
    clear() { for (const k in this.lists) this.lists[k].length = 0; }
    // x, z — середина основания; w, h, d — размеры
    add(form, x, y, z, w, h, d, color, kind = 0, seed = 0, block = 25, yaw = 0) { (this.lists[form] ??= []).push(x, y, z, w, h, d, ...rgb(color), kind, seed, block, yaw); }
    upload(usage) {
      for (const name in this.lists) {
        const b = this.batches[name] ??= batch(name), data = this.lists[name];
        gl.bindBuffer(gl.ARRAY_BUFFER, b.items); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), usage); b.count = data.length / FLOATS;
      }
    }
    draw() { for (const b of Object.values(this.batches)) if (b.count) { gl.bindVertexArray(b.vao); gl.drawArraysInstanced(gl.TRIANGLES, 0, b.vertices, b.count); } }
  }
  const still = new Pile(), moving = new Pile(), empty = gl.createVertexArray();

  // --- буферы кадра ---
  const texture = (w, h, format, base, type, filter) => { const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t); gl.texImage2D(gl.TEXTURE_2D, 0, format, w, h, 0, base, type, null);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, filter], [gl.TEXTURE_MAG_FILTER, filter], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v); return t; };
  const target = (color, depth) => { const f = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, f); if (color) gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, color, 0); if (depth) gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, depth, 0); return f; };
  const SHADOW = 2048, shadowMap = texture(SHADOW, SHADOW, gl.DEPTH_COMPONENT24, gl.DEPTH_COMPONENT, gl.UNSIGNED_INT, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_COMPARE_MODE, gl.COMPARE_REF_TO_TEXTURE);
  const shadowTarget = target(null, shadowMap);
  let W = 0, H = 0, frameBuffers = null;
  function resize(w, h) {
    if (w === W && h === H) return;
    W = canvas.width = w; H = canvas.height = h;
    if (frameBuffers) { frameBuffers.targets.forEach(f => gl.deleteFramebuffer(f)); frameBuffers.textures.forEach(t => gl.deleteTexture(t)); frameBuffers.renders.forEach(r => gl.deleteRenderbuffer(r)); }
    const samples = Math.min(4, gl.getParameter(gl.MAX_SAMPLES)), many = gl.createFramebuffer(), renders = [gl.createRenderbuffer(), gl.createRenderbuffer()];
    gl.bindFramebuffer(gl.FRAMEBUFFER, many);
    [[gl.RGBA16F, gl.COLOR_ATTACHMENT0], [gl.DEPTH_COMPONENT24, gl.DEPTH_ATTACHMENT]].forEach(([f, a], i) => { gl.bindRenderbuffer(gl.RENDERBUFFER, renders[i]); gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, f, w, h); gl.framebufferRenderbuffer(gl.FRAMEBUFFER, a, gl.RENDERBUFFER, renders[i]); });
    const hw = w >> 1 || 1, hh = h >> 1 || 1, qw = w >> 2 || 1, qh = h >> 2 || 1;
    const color = texture(w, h, gl.RGBA16F, gl.RGBA, gl.HALF_FLOAT, gl.LINEAR), depth = texture(w, h, gl.DEPTH_COMPONENT24, gl.DEPTH_COMPONENT, gl.UNSIGNED_INT, gl.NEAREST);
    const small = (a, b) => texture(a, b, gl.RGBA16F, gl.RGBA, gl.HALF_FLOAT, gl.LINEAR), a1 = small(hw, hh), a2 = small(hw, hh), b1 = small(qw, qh), b2 = small(qw, qh);
    const textures = [color, depth, a1, a2, b1, b2], targets = [many, target(color, depth), target(a1), target(a2), target(b1), target(b2)];
    frameBuffers = {textures, targets, renders, hw, hh, qw, qh};
  }

  // --- камера ---
  const NEAR = 2, FAR = 60, FOV = .44, center = [middle[0], .25, middle[1]];
  const camera = {turn: .7854, tilt: .62, zoom: 1};
  let view = null, eye = [0, 0, 0], fit = 1;
  function aim() {
    const aspect = W / H, reach = size * .5 / Math.tan(FOV / 2);
    fit = reach * Math.max(1.06, 1.42 / aspect) + 1;
    const d = fit / camera.zoom, c = Math.cos(camera.tilt);
    eye = [center[0] + Math.sin(camera.turn) * c * d, center[1] + Math.sin(camera.tilt) * d, center[2] + Math.cos(camera.turn) * c * d];
    view = mul(lens(FOV, aspect, NEAR, FAR), look(eye, center));
  }
  // Точка мира → доли экрана
  function project(x, y, z) {
    const m = view, w = m[3] * x + m[7] * y + m[11] * z + m[15];
    return [(m[0] * x + m[4] * y + m[8] * z + m[12]) / w * .5 + .5, .5 - (m[1] * x + m[5] * y + m[9] * z + m[13]) / w * .5];
  }
  // Луч из точки экрана (доли) → начало и направление
  function ray(u, v) {
    const f = unit(sub(center, eye)), s = unit(cross(f, [0, 1, 0])), up = cross(s, f), t = Math.tan(FOV / 2), a = (u * 2 - 1) * t * W / H, b = (1 - v * 2) * t;
    return [eye, unit(f.map((n, i) => n + s[i] * a + up[i] * b))];
  }

  const bind = (unitIndex, t, where) => { gl.activeTexture(gl.TEXTURE0 + unitIndex); gl.bindTexture(gl.TEXTURE_2D, t); gl.uniform1i(where, unitIndex); };
  function quad(to, w, h) { gl.bindFramebuffer(gl.FRAMEBUFFER, to); gl.viewport(0, 0, w, h); gl.bindVertexArray(empty); gl.drawArrays(gl.TRIANGLES, 0, 3); }

  function draw({sunDir, sunColor, zenith, horizon, night, wet, haze, exposure, time, lit}) {
    aim(); moving.upload(gl.DYNAMIC_DRAW);
    const dir = unit(sunDir), away = 24, sun = mul(ortho(size * .86, 1, 48), look(center.map((c, i) => c + dir[i] * away), center));
    gl.enable(gl.DEPTH_TEST); gl.enable(gl.CULL_FACE);

    gl.bindFramebuffer(gl.FRAMEBUFFER, shadowTarget); gl.viewport(0, 0, SHADOW, SHADOW); gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.useProgram(depthOnly.p); gl.uniformMatrix4fv(depthOnly.u.uSun, false, sun); gl.disable(gl.CULL_FACE); still.draw(); moving.draw(); gl.enable(gl.CULL_FACE);

    const [many, single, ao1, ao2, glow1, glow2] = frameBuffers.targets, [color, depth, aoA, aoB, glowA, glowB] = frameBuffers.textures;
    gl.bindFramebuffer(gl.FRAMEBUFFER, many); gl.viewport(0, 0, W, H); gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.depthMask(false); gl.disable(gl.DEPTH_TEST); gl.useProgram(skyDome.p); gl.uniform3fv(skyDome.u.uZenith, zenith); gl.uniform3fv(skyDome.u.uHorizon, horizon.map(v => v * (1 - night * .2)));
    gl.uniform1f(skyDome.u.uTilt, 1 - project(center[0] - Math.sin(camera.turn) * 300, 0, center[2] - Math.cos(camera.turn) * 300)[1]); gl.bindVertexArray(empty); gl.drawArrays(gl.TRIANGLES, 0, 3); gl.depthMask(true); gl.enable(gl.DEPTH_TEST);

    const u = solid.u; gl.useProgram(solid.p);
    gl.uniformMatrix4fv(u.uView, false, view); gl.uniformMatrix4fv(u.uSun, false, sun);
    for (const [k, v] of [['uEye', eye], ['uSunDir', dir], ['uSunColor', sunColor], ['uZenith', zenith], ['uHorizon', horizon], ['uCenter', center]]) gl.uniform3fv(u[k], v);
    for (const [k, v] of [['uNight', night], ['uWet', wet], ['uTime', time], ['uStep', step], ['uRoad', road], ['uSize', size], ['uHaze', haze]]) gl.uniform1f(u[k], v);
    gl.uniform1fv(u.uLit, lit); bind(0, shadowMap, u.uShadow);
    still.draw(); moving.draw();

    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, many); gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, single);
    gl.blitFramebuffer(0, 0, W, H, 0, 0, W, H, gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT, gl.NEAREST);
    gl.disable(gl.DEPTH_TEST); gl.disable(gl.CULL_FACE);
    const {hw, hh, qw, qh} = frameBuffers;
    gl.useProgram(occlusion.p); bind(0, depth, occlusion.u.uDepth); gl.uniform2f(occlusion.u.uPixel, 1 / W, 1 / H); gl.uniform1f(occlusion.u.uNear, NEAR); gl.uniform1f(occlusion.u.uFar, FAR); gl.uniform1f(occlusion.u.uScale, H * .42); quad(ao1, hw, hh);
    gl.useProgram(blur.p);
    const soften = (from, to, x, y, w, h, cut = 0) => { bind(0, from, blur.u.uImage); gl.uniform2f(blur.u.uDir, x, y); gl.uniform1f(blur.u.uCut, cut); quad(to, w, h); };
    soften(aoA, ao2, .7 / hw, 0, hw, hh); soften(aoB, ao1, 0, .7 / hh, hw, hh);
    soften(color, glow1, 1 / qw, 0, qw, qh, .55); soften(glowA, glow2, 0, 1.4 / qh, qw, qh); soften(glowB, glow1, 2.4 / qw, 0, qw, qh); soften(glowA, glow2, 0, 2.4 / qh, qw, qh);
    gl.useProgram(finish.p); bind(0, color, finish.u.uImage); bind(1, aoA, finish.u.uShade); bind(2, glowB, finish.u.uGlow);
    gl.uniform1f(finish.u.uExposure, exposure); gl.uniform1f(finish.u.uNight, night); quad(null, W, H);
  }
  return {still, moving, camera, resize, draw, project, ray, ready: () => still.upload(gl.STATIC_DRAW)};
}
