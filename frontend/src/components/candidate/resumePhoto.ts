import type {ResumePhoto} from '../../types/candidate'

export const MAX_PHOTO_BYTES=5*1024*1024
export const MAX_PHOTO_PIXELS=16_000_000
export const lowResolution=(photo:Pick<ResumePhoto,'width'|'height'>)=>photo.width<300||photo.height<400

export async function readResumePhoto(file:File):Promise<ResumePhoto>{
  if(file.size===0||file.size>MAX_PHOTO_BYTES)throw new Error('请选择不超过 5 MiB 的 JPG 或 PNG 照片。')
  const source=new Uint8Array(await file.arrayBuffer())
  const png=source.length>=24&&[137,80,78,71,13,10,26,10].every((v,i)=>source[i]===v)
  const jpeg=source[0]===255&&source[1]===216&&source[2]===255
  if(!png&&!jpeg)throw new Error('照片实际格式须为 JPG 或 PNG。')
  const bitmap=await createImageBitmap(file,{imageOrientation:'from-image'})
  try{
    if(!bitmap.width||!bitmap.height||bitmap.width*bitmap.height>MAX_PHOTO_PIXELS)throw new Error('照片超过 1600 万像素，请选择较小的原图。')
    const canvas=document.createElement('canvas');canvas.width=bitmap.width;canvas.height=bitmap.height
    const context=canvas.getContext('2d');if(!context)throw new Error('当前浏览器无法读取照片。')
    context.drawImage(bitmap,0,0)
    const blob=await new Promise<Blob>((resolve,reject)=>canvas.toBlob(value=>value?resolve(value):reject(new Error('照片读取失败。')),'image/png'))
    if(blob.size>MAX_PHOTO_BYTES)throw new Error('纠正方向后的照片超过 5 MiB，请选择较小的原图。')
    const bytes=new Uint8Array(await blob.arrayBuffer());let binary=''
    for(let offset=0;offset<bytes.length;offset+=8192)binary+=String.fromCharCode(...bytes.subarray(offset,offset+8192))
    const digest=new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))
    return {media_type:'image/png',data_base64:btoa(binary),width:bitmap.width,height:bitmap.height,sha256:Array.from(digest,value=>value.toString(16).padStart(2,'0')).join('')}
  }finally{bitmap.close()}
}
