function [ProbeSpec, TransmitSpec, ReceiveSpec] = translateVsxToEchoFrameStructs( ...
    Resource, Trans, TX, Receive, ProbeSpec, TransmitSpec, ReceiveSpec ...
)
% Translate Verasonics sequence structs into EchoFrame structs.
%
% Parameters
% ----------
% Resource : struct
%     Verasonics Resource struct.
% Trans : struct
%     Verasonics probe/transducer struct.
% TX : struct array
%     Verasonics transmit definitions.
% Receive : struct array
%     Verasonics receive definitions.
% ProbeSpec : struct
%     EchoFrame probe specification.
% TransmitSpec : struct
%     EchoFrame transmit specification.
% ReceiveSpec : struct
%     EchoFrame receive specification.
%
% Returns
% -------
% ProbeSpec : struct
%     Updated probe specification.
% TransmitSpec : struct
%     Updated transmit specification.
% ReceiveSpec : struct
%     Updated receive specification.

% SPDX-License-Identifier: LGPL-3.0-or-later
% Adapted and modified from EchoFrame (https://github.com/BrainEchoLab/EchoFrame),
% echoframe/matlab/core/verasonics/vsx_to_ef_structs.m.
% Copyright (c) 2022-2026 EchoFrame Contributors. Unlike the rest of Effusive,
% this file is under the GNU Lesser General Public License, version 3 or
% later: see LICENSES/LGPL-3.0-or-later.txt.

    ProbeSpec.nElementsX = Trans.numelements;
    ProbeSpec.nElementsY = 0;
    ProbeSpec.pitchX = Trans.spacingMm / 1e3;
    ProbeSpec.pitchY = 0;
    ProbeSpec.Fc = Trans.frequency * 1e6;
    ProbeSpec.element_position = Trans.ElementPos;

    steer = [TX.Steer] * 180 / pi;
    transmitDelays = [TX(:).Delay] / (Trans.frequency * 1e6);
    transmitDelays = reshape(transmitDelays, ProbeSpec.nElementsX, 1, length(TX));

    TransmitSpec.c0 = Resource.Parameters.speedOfSound;
    TransmitSpec.type = 'planewave';
    TransmitSpec.steerX = steer(1:2:end);
    TransmitSpec.steerY = steer(1:2:end);
    TransmitSpec.apodization = TX(1).Apod';
    TransmitSpec.transmitDelays = transmitDelays;
    TransmitSpec.nTransmission = length(TX);

    if ~isfield(ReceiveSpec, 'channel2ElementMap')
        if ~isfield(Trans, 'ConnectorES') || isempty(Trans.ConnectorES)
            error('Trans.ConnectorES is required to build channel2ElementMap.');
        end
        ReceiveSpec.channel2ElementMap = Trans.ConnectorES - 1;
    end
    if ~isfield(ReceiveSpec, 'Fs')
        try
            ReceiveSpec.Fs = Receive(1).demodFrequency * Receive(1).samplesPerWave * 1e6;
        catch
            ReceiveSpec.Fs = ReceiveSpec.Fs_iq;
        end
    end
    if ~isfield(ReceiveSpec, 'rfDataType')
        ReceiveSpec.rfDataType = 'int16';
    end

end
