<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
const props=withDefaults(defineProps<{id:string;label:string;modelValue:string[];options:{value:string;label:string}[];placeholder?:string;emptyMessage?:string}>(),{placeholder:'Choose options',emptyMessage:'No options available.'})
const emit=defineEmits<{'update:modelValue':[value:string[]]}>()
const open=ref(false),container=ref<HTMLElement>(),trigger=ref<HTMLButtonElement>()
const selectedNames=computed(()=>props.options.filter(o=>props.modelValue.includes(o.value)).map(o=>o.label))
const caption=computed(()=>!selectedNames.value.length?props.placeholder:selectedNames.value.length===1?selectedNames.value[0]:`${selectedNames.value.length} selected`)
function toggle(value:string,checked:boolean){emit('update:modelValue',checked?[...new Set([...props.modelValue,value])]:props.modelValue.filter(v=>v!==value))}
function outside(event:PointerEvent){if(!container.value?.contains(event.target as Node))open.value=false}
function leave(event:FocusEvent){if(!container.value?.contains(event.relatedTarget as Node))open.value=false}
function escape(){open.value=false;trigger.value?.focus()}
async function arrow(){open.value=true;await nextTick();container.value?.querySelector<HTMLInputElement>('input')?.focus()}
onMounted(()=>document.addEventListener('pointerdown',outside))
onUnmounted(()=>document.removeEventListener('pointerdown',outside))
</script>
<template>
 <div class="form-field">
  <span :id="id+'-label'">{{label}}</span>
  <div ref="container" class="receiver-select" @keydown.esc.prevent.stop="escape" @focusout="leave">
   <button ref="trigger" type="button" class="dropdown-trigger" :title="selectedNames.join(', ')" :aria-labelledby="id+'-label '+id+'-caption'" :aria-expanded="open" :aria-controls="id+'-options'" @click="open=!open" @keydown.down.prevent="arrow"><span :id="id+'-caption'">{{caption}}</span><span aria-hidden="true">▾</span></button>
   <div v-if="open" :id="id+'-options'" class="receiver-options" role="group" :aria-labelledby="id+'-label'">
    <p v-if="!options.length" class="muted">{{emptyMessage}}</p>
    <label v-for="option in options" :key="option.value" class="check"><input type="checkbox" :checked="modelValue.includes(option.value)" @change="toggle(option.value,($event.target as HTMLInputElement).checked)">{{option.label}}</label>
    <div v-if="options.length" class="actions"><button type="button" @click="emit('update:modelValue',options.map(o=>o.value))">Select all</button><button type="button" :disabled="!modelValue.length" @click="emit('update:modelValue',[])">Clear</button></div>
   </div>
  </div>
 </div>
</template>
