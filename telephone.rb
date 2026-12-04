set_volume! 1
set :depth, 0

# ── settings ──────────────────────────────────────────────────────────
samps       = File.expand_path('~/Developer/ancestor-telephone/audio') + '/'
repeat_from = 5             # from this depth on, her answer keeps coming back every 6 beats
fade_out    = 8             # beats for the music to fade when 0 is pressed
hush        = 3             # beats of silence before her last line
last_line   = "#{samps}31_nainai.wav"   # the one thing left

# ── the tracker ───────────────────────────────────────────────────────
define :depth_of do |n|     # keeps any count inside 1 → 9
  [[n, 1].max, 9].min
end

define :k do                # depth: how many questions have been asked this call, 1 → 9
  depth_of(get(:depth) || 1)
end

define :ask do |q|          # every question goes through here: q picks the clip, the count sets the depth
  depth = q.zero? ? (get(:depth) || 1) : (get(:depth) || 0) + 1
  set :depth, depth
  set :ask, [q, depth_of(depth)]
end

define :wait_voice do       # # on the keypad: hush every voice, leave the music and the depth alone
  set :take, :waiting       # stops any repeating answer
  cue :wait
end

# ── how depth shapes the sound: the only place you tune ──────────────
define :room_note do |d|    # the note she dissolves into: drifts up an octave over the whole call
  (ring :g2, :g2, :g2, :b2, :b2, :d3, :d3, :g3, :g3)[d - 1]
end

define :fx_for do |d|
  {
    distortion: { distort: 0.05 * d },             # 0.05 → 0.45
    reverb:     { room: 0.05 * d },                # 0.05 → 0.45
    echo:       { mix: 0.1 * d },                  # 0.1 → 0.9
    notes:      { amp: ((d - 1) / 8.0) ** 2 },     # silent at 1, barely at 2, obvious by 4, swelling by 6
    voice:      { amp: 1 },                        # your call
    dissolve:   { mix: 0.01 * d * d, decay: 0.02 * d * d },   # quadratic
    top:        { cutoff: 130 - 0.5 * d * d }      # quadratic: open until ~4, ~1.5 kHz at 9
  }
end

# keeps one fx in step with the depth: wakes on each question and eases to the new values
define :follow_k do |part, node|
  live_loop :"follow_#{part}" do
    q, d = sync :ask
    control node, **fx_for(d)[part] unless q.zero?   # at 0 the sound holds its shape while it fades
  end
end

start = fx_for(k)

# ── the music ─────────────────────────────────────────────────────────
use_synth :hollow
with_fx :distortion, mix: 0.7, amp_slide: fade_out, distort_slide: 2, **start[:distortion] do |dist|
  follow_k :distortion, dist

  live_loop :master do                       # 0 fades everything; any other question brings it back
    q, d = sync :ask
    control dist, amp: (q.zero? ? 0 : 1)
  end

  with_fx :reverb, mix: 0.7, room_slide: 2, **start[:reverb] do |verb|
    follow_k :reverb, verb

    with_fx :echo, mix_slide: 2, **start[:echo] do |echo|
      follow_k :echo, echo

      # ── notes ───────────────────────────────────────────────────────
      with_fx :level, amp_slide: 12, **start[:notes] do |notes|   # creeps in slowly
        follow_k :notes, notes

        live_loop :note1 do
          use_synth :bass_foundation
          play scale(:g4, :major_pentatonic, num_octaves: 3).choose, attack: 2, sustain: 2, release: 2*k, cutoff: 100-10*k, amp: 0.5
          sleep [2, 5].choose
        end

        live_loop :note2 do
          play (chord :f3, :dom7).choose, attack: 2*k, release: 4*k
          sleep 10
        end

        live_loop :note3 do
          play (chord :c4, :major7).choose, attack: 2, release: 3*k
          sleep 4
        end

        live_loop :note4 do
          use_synth :dark_ambience
          play [:c3, :g3].choose, attack: 3, sustain: 2, amp: 0.2*k
          sleep 6
        end
      end

      # ── voices ──────────────────────────────────────────────────────
      with_fx :level, amp_slide: 0.5, **start[:voice] do |voice|
        follow_k :voice, voice

        live_loop :voice_wait do             # # fades all voices out; the next question brings them back
          sync :wait
          control voice, amp: 0, amp_slide: 1
        end

        live_loop :mom do                    # on questions 6 and 7, mom passes through once, a moment after
          q, d = sync :ask
          if [6, 7].include?(q)
            sleep rrand(1.5, 4)
            sample "#{samps}#{q}_mom.wav", amp: 0.5, pan: rrand(-0.5, 0.5) if get(:ask)[0] == q
          end
        end

        with_fx :lpf, cutoff_slide: 2, **start[:top] do |top|        # cuts the buzzy top as she dissolves
          follow_k :top, top

          # a tiny echo tuned to a slowly rising note rings like a room, so her voice melts into the key
          with_fx :echo, phase: rt(1.0 / midi_to_hz(room_note(k))), phase_slide: 6,
                         mix_slide: 2, decay_slide: 2, **start[:dissolve] do |dissolve|
            follow_k :dissolve, dissolve

            live_loop :drift do              # the room's pitch follows a few beats later, at its own pace
              q, d = sync :ask
              unless q.zero?
                sleep rrand(2, 8)
                control dissolve, phase: rt(1.0 / midi_to_hz(room_note(d)))
              end
            end

            live_loop :samples do
              q, d = sync :ask
              take = tick
              set :take, take                # any question, even 0, silences older repeats

              if q > 0
                clip = "#{samps}#{q}_nainai.wav"
                sample clip                  # her answer, right away

                if d >= repeat_from
                  in_thread do               # replay every 6 beats until the next question
                    loop do
                      sleep 6
                      stop unless get(:take) == take
                      sample clip
                    end
                  end
                end
              end
            end
          end
        end
      end

    end
  end
end

# ── the ending: outside every effect, just her ───────────────────────
live_loop :last_line do
  q, d = sync :ask
  if q.zero?
    sleep fade_out + hush
    if get(:ask)[0] == 0                     # unless someone asked something else in the meantime
      sample last_line
      # end_call                             # uncomment to hang up after her last word
    end
  end
end

live_loop :debug do
  q, = get(:ask) || [nil]
  puts "question = #{q}, depth = #{k}"
  sleep 1
end


# ── the phone ─────────────────────────────────────────────────────────
use_osc "localhost", 5051   # lets end_call reach the bridge

define :picked_up do
  set :depth, 0             # every call starts on the surface
end

define :answer do |key|
  puts "caller asked: #{key}"
  case key
  when "family_from"    then ask 1        # 1 · where is our family from?
  when "parents_from"   then ask 2        # 2 · where were your parents from?
  when "poor"           then ask 3        # 3 · were we poor?
  when "met_grandpa"    then ask 4        # 4 · how did you meet my grandfather?
  when "mother_cried"   then ask 5        # 5 · did your mother cry frequently?
  when "believe_god"    then ask 6        # 6 · do you believe in god?
  when "music_god"      then ask 7        # 7 · is music god?
  when "tell_me"        then ask 8        # 8
  when "desire"         then ask 9        # 9
  when "silence"        then ask 0        # 0 · the music fades, and then just her
  when "wait"           then wait_voice   # # · she stops talking, the music carries on
  end
end

define :hung_up do
  # they hung up
end

define :end_call do         # call this anywhere to hang up on them
  osc "/hangup"
end

live_loop :call_start do
  sync "/osc*/call/start"
  set :on_call, true
  picked_up
end

live_loop :keypad_listener do
  key = sync("/osc*/said")[0]
  answer key
end

live_loop :call_end do
  sync "/osc*/call/end"
  set :on_call, false
  hung_up
end
