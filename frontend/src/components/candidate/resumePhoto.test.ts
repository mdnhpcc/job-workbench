import {afterEach,describe,expect,it,vi} from 'vitest'
import {lowResolution,MAX_PHOTO_BYTES,readResumePhoto} from './resumePhoto'

afterEach(()=>vi.unstubAllGlobals())
describe('local resume photo decoding',()=>{
  const png=new Uint8Array([137,80,78,71,13,10,26,10,...Array(16).fill(0)])
  function decoder(width=600,height=840){
    const close=vi.fn(),draw=vi.fn(),canvas={width:0,height:0,getContext:()=>({drawImage:draw}),toBlob:(done:(blob:Blob)=>void)=>done(new Blob([png],{type:'image/png'}))}
    const decode=vi.fn(async()=>({width,height,close}))
    vi.stubGlobal('createImageBitmap',decode);vi.stubGlobal('document',{createElement:()=>canvas})
    return {decode,close,draw,canvas}
  }
  it('decodes actual bytes with EXIF orientation, keeps dimensions, and hashes the canonical PNG',async()=>{
    const image=decoder(840,600)
    const file=new File([png],'portrait.dat',{type:'application/octet-stream'})
    const photo=await readResumePhoto(file)
    expect(image.decode).toHaveBeenCalledWith(file,{imageOrientation:'from-image'})
    expect(photo.width).toBe(840);expect(photo.height).toBe(600)
    expect(image.canvas.width).toBe(840);expect(image.canvas.height).toBe(600)
    expect(image.draw).toHaveBeenCalledWith(expect.anything(),0,0)
    expect(photo.media_type).toBe('image/png');expect(photo.sha256).toMatch(/^[0-9a-f]{64}$/)
    expect(atob(photo.data_base64).length).toBe(png.length);expect(image.close).toHaveBeenCalledOnce()
  })
  it('accepts JPEG bytes independently of filename and rejects fake extensions before decoding',async()=>{
    const image=decoder()
    await readResumePhoto(new File([new Uint8Array([255,216,255,224])],'anything.png'))
    await expect(readResumePhoto(new File(['not an image'],'fake.jpg',{type:'image/jpeg'}))).rejects.toThrow('实际格式')
    expect(image.decode).toHaveBeenCalledOnce()
  })
  it('bounds bytes and decoded pixels and releases images on failure',async()=>{
    const image=decoder(5000,5000)
    await expect(readResumePhoto(new File([png],'large.png'))).rejects.toThrow('1600')
    expect(image.close).toHaveBeenCalledOnce()
    await expect(readResumePhoto(new File([new Uint8Array(MAX_PHOTO_BYTES+1)],'huge.jpg'))).rejects.toThrow('5 MiB')
    await expect(readResumePhoto(new File([],'empty.png'))).rejects.toThrow('5 MiB')
  })
  it('reports low clarity without rejecting a small photo',async()=>{
    decoder(120,160)
    expect(lowResolution(await readResumePhoto(new File([png],'small.png')))).toBe(true)
    expect(lowResolution({width:600,height:840})).toBe(false)
  })
})
