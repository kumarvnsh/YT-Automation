<# Rebuild 32px character/tile atlases and 64px room props from the ImageGen originals. No network or API key.
   Import each PNG into Aseprite as a 32x32 grid; rows are down, left, right, up.
   Each row has neutral, left stride, neutral, right stride at 120 ms/frame. #>
param([string]$ProjectRoot = (Split-Path $PSScriptRoot -Parent))
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
public static class OfficeAtlas {
    static Rectangle Bounds(Bitmap b, Rectangle cell) {
        int l=cell.Right, t=cell.Bottom, r=cell.Left, d=cell.Top;
        for(int y=cell.Top;y<cell.Bottom;y++) for(int x=cell.Left;x<cell.Right;x++) {
            if(b.GetPixel(x,y).A < 160) continue;
            l=Math.Min(l,x); t=Math.Min(t,y); r=Math.Max(r,x+1); d=Math.Max(d,y+1);
        }
        if(r<=l || d<=t) throw new Exception("Empty atlas cell");
        return Rectangle.FromLTRB(l,t,r,d);
    }
    public static void Build(string input, string output, bool tiles, int cellSize, bool props) {
        int atlasSize=cellSize*4;
        using(var src=new Bitmap(input)) using(var dst=new Bitmap(atlasSize,atlasSize,PixelFormat.Format32bppArgb)) {
            var cells=new Rectangle[16]; int maxW=0,maxH=0;
            for(int i=0;i<16;i++) {
                var cell=Rectangle.FromLTRB(i%4*src.Width/4,i/4*src.Height/4,(i%4+1)*src.Width/4,(i/4+1)*src.Height/4);
                cells[i]=tiles ? cell : Bounds(src,cell);
                maxW=Math.Max(maxW,cells[i].Width); maxH=Math.Max(maxH,cells[i].Height);
            }
            double ratio=Math.Min((cellSize-4.0)/maxW,(cellSize-2.0)/maxH);
            var pixels=new List<Color>();
            for(int i=0;i<16;i++) {
                var b=cells[i];
                if(props) ratio=Math.Min((cellSize-4.0)/b.Width,(cellSize-4.0)/b.Height);
                int w=tiles?cellSize:Math.Max(1,(int)Math.Round(b.Width*ratio));
                int h=tiles?cellSize:Math.Max(1,(int)Math.Round(b.Height*ratio));
                int ox=i%4*cellSize+(cellSize-w)/2, oy=i/4*cellSize+cellSize-1-h;
                if(tiles) oy=i/4*cellSize;
                for(int y=0;y<h;y++) for(int x=0;x<w;x++) {
                    var p=src.GetPixel(b.X+Math.Min(b.Width-1,(int)((x+.5)*b.Width/w)),b.Y+Math.Min(b.Height-1,(int)((y+.5)*b.Height/h)));
                    if(p.A<160) continue;
                    var color=Color.FromArgb(255,p.R,p.G,p.B);
                    dst.SetPixel(ox+x,oy+y,color); pixels.Add(color);
                }
            }
            // Median-cut palette across ALL frames, so skin and clothing do not shimmer.
            var boxes=new List<List<Color>> { pixels }; int limit=tiles||props?64:16;
            while(boxes.Count<limit) {
                int best=-1,spread=-1,axis=0;
                for(int i=0;i<boxes.Count;i++) {
                    if(boxes[i].Count<2) continue;
                    for(int a=0;a<3;a++) {
                        int lo=255,hi=0;
                        foreach(var p in boxes[i]) { int v=a==0?p.R:a==1?p.G:p.B; lo=Math.Min(lo,v); hi=Math.Max(hi,v); }
                        if(hi-lo>spread) { best=i; spread=hi-lo; axis=a; }
                    }
                }
                if(best<0 || spread==0) break;
                var box=boxes[best]; int channel=axis;
                box.Sort((a,b)=>(channel==0?a.R:channel==1?a.G:a.B).CompareTo(channel==0?b.R:channel==1?b.G:b.B));
                int mid=box.Count/2; boxes.RemoveAt(best); boxes.Add(box.GetRange(0,mid)); boxes.Add(box.GetRange(mid,box.Count-mid));
            }
            var palette=new List<Color>();
            foreach(var box in boxes) { long r=0,g=0,b=0; foreach(var p in box) {r+=p.R;g+=p.G;b+=p.B;} palette.Add(Color.FromArgb((int)(r/box.Count),(int)(g/box.Count),(int)(b/box.Count))); }
            for(int y=0;y<atlasSize;y++) for(int x=0;x<atlasSize;x++) {
                var p=dst.GetPixel(x,y); if(p.A==0) continue;
                int distance=int.MaxValue; Color nearest=p;
                foreach(var q in palette) { int d=(p.R-q.R)*(p.R-q.R)+(p.G-q.G)*(p.G-q.G)+(p.B-q.B)*(p.B-q.B); if(d<distance) {distance=d; nearest=q;} }
                dst.SetPixel(x,y,nearest);
            }
            dst.Save(output,ImageFormat.Png);
        }
    }
}
'@
$source = Join-Path $ProjectRoot 'assets\characters\office-sprites'
$destination = Join-Path $ProjectRoot 'studio_hq\ui\public\office'
New-Item -ItemType Directory -Path $destination -Force | Out-Null
foreach ($name in @('jarvis','histold','shotsnip','debugandchill','operations','tiles')) {
    [OfficeAtlas]::Build((Join-Path $source "$name-source.png"), (Join-Path $destination "$name.png"), ($name -eq 'tiles'), 32, $false)
    Write-Output "Built $name.png (128x128, 32px cells)"
}
foreach ($name in @('strategy-props','studio-props','operations-props','histold-props','shotsnip-props','debugandchill-props')) {
    [OfficeAtlas]::Build((Join-Path $source "$name-source.png"), (Join-Path $destination "$name.png"), $false, 64, $true)
    Write-Output "Built $name.png (256x256, 64px prop cells)"
}
[OfficeAtlas]::Build((Join-Path $source 'common-props-source.png'), (Join-Path $destination 'common-props.png'), $true, 64, $false)
Write-Output 'Built common-props.png (256x256, indoor floors, common-area props and rover views)'
$manifest = @{
    frameSize = 32; columns = 4; rows = @('down','left','right','up'); frameMilliseconds = 120
    anchor = @(16,31); characters = @('jarvis','histold','shotsnip','debugandchill','operations')
    propCellSize = 64; propAtlases = @('strategy-props','studio-props','operations-props','histold-props','shotsnip-props','debugandchill-props','common-props')
    palette = @{characters = 16; tiles = 64; props = 64}; source = 'Built-in ImageGen, normalized with build_office_sprites.ps1'
}
$manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $destination 'manifest.json') -Encoding utf8
