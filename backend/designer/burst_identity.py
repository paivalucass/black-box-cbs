"""Join native burst observations by the identity carried on each packet."""
import math


def members(vectors, module, observations, size):
    burst_ids = vectors.get((module, 'burstId:vector'), [])
    member_indices = vectors.get((module, 'memberIndex:vector'), [])
    if len(burst_ids) != len(observations) or len(member_indices) != len(observations):
        raise ValueError(f'{module}: missing or misaligned burst identity observations')
    for (time, _), (id_time, burst), (index_time, member) in zip(observations, burst_ids, member_indices):
        if (time != id_time or time != index_time or not math.isfinite(burst) or burst != int(burst)
                or burst < 0 or not math.isfinite(member) or member != int(member) or not 0 <= member < size):
            raise ValueError(f'{module}: invalid burst identity observation')
        yield int(burst), int(member)


class BurstSource:
    def __init__(self, vectors, module, source, size, warmup, end):
        self.size = size
        self.packet_count = len(source)
        self.first_packet = len(source)
        self.generated = []
        previous_time = -math.inf
        include = False
        for position, (burst, member) in enumerate(members(vectors, module, source, size)):
            time = source[position][0]
            if (burst, member) != divmod(position, size) or time < previous_time:
                raise ValueError(f'{module}: missing, duplicate or out-of-order source member at {position}')
            previous_time = time
            if member == 0:
                include = warmup <= time < end
            if include and time < end:
                if not self.generated:
                    self.first_packet = position
                self.generated.append(time)

    def match(self, vectors, module, arrivals):
        received = {}
        observation_by_packet = {}
        duplicates = 0
        for observation, (burst, member) in enumerate(members(vectors, module, arrivals, self.size)):
            position = burst * self.size + member
            if position >= self.packet_count:
                raise ValueError(f'{module}: received unknown source member ({burst}, {member})')
            index = position - self.first_packet
            if not 0 <= index < len(self.generated):
                continue  # Generation was outside the source cohort.
            arrival, delay = arrivals[observation]
            if not math.isfinite(delay) or delay < 0 or arrival < self.generated[index]:
                raise ValueError(f'{module}: invalid timing for ({burst}, {member})')
            if index in received:
                duplicates += 1
                continue
            received[index] = (arrival, delay)
            observation_by_packet[index] = observation
        return received, observation_by_packet, duplicates
